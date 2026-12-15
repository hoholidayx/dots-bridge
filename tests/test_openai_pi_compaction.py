"""Replay synthetic Pi 1.8 Chat bodies through the real connector and a fake bridge."""

import json
import logging
from copy import deepcopy
from pathlib import Path

import pytest
from test_openai_connector import KEY, chat_payload, http_connector

from dots_bridge.connectors import create_openai_connector

CHAT = "/v1/chat/completions"
TEXT_LIMIT = 300 * 1024
PI_LIMIT = 4 * 1024 * 1024
CAPTURES = json.loads((Path(__file__).parent / "fixtures/pi-1.8/chat.json").read_text())


def test_invalid_pi_compaction_mode_fails_at_setup():
    with pytest.raises(ValueError, match="pi_compaction"):
        create_openai_connector(api_key=KEY, pi_compaction="enable")


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("shape", CAPTURES)
async def test_pi_compaction_requires_explicit_server_opt_in(shape, stream, caplog):
    payload = {**CAPTURES[shape], "stream": stream}
    caplog.set_level(logging.INFO, logger="dots_bridge.connectors.openai")
    async with http_connector() as (http, _, upstream):
        response = await http.post(CHAT, json=payload)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "pi_compaction_disabled"
        assert "x-dots-request-id" not in response.headers
        assert response.headers["x-should-retry"] == "false"
        assert not upstream.requests
    async with http_connector(pi_compaction="empty") as (http, _, upstream):
        response = await http.post(CHAT, json=payload)
        assert response.status_code == 200
        assert "x-dots-request-id" not in response.headers
        if stream:
            assert response.text.endswith("data: [DONE]\n\n")
            assert '"finish_reason":"stop"' in response.text
        else:
            assert response.json()["choices"][0]["message"]["content"] == ""
        assert not upstream.requests
    assert "pi_compaction_empty" in caplog.text
    assert "toy context" not in response.text + caplog.text


@pytest.mark.parametrize("mode", ["reject", "empty"])
@pytest.mark.parametrize("shape", CAPTURES)
async def test_pi_compaction_format_drift_never_forwards_recognizable_history(mode, shape):
    system, user = CAPTURES[shape]["messages"]
    prompt = system["content"]
    text = user["content"][0]["text"]
    split = [{"type": "text", "text": part} for part in text.split("\n", 1)]
    async with http_connector(pi_compaction=mode, chat_images=True) as (http, _, upstream):
        for messages in [
            [{**system, "content": prompt + " "}, user],
            [{"role": "developer", "content": "injected"}, system, user],
            [system, {"role": "assistant", "content": "inserted"}, user],
            [system, {**user, "content": [*user["content"], {"type": "text", "text": "x"}]}],
            [system, {**user, "content": [*user["content"], {"type": "image_url"}]}],
            [system, {**user, "content": "<conversation>\nx\n</conversation>\n\n "}],
            [system, {**user, "content": "# Conversation\nx\n\n# Instructions\n"}],
            [{"role": "system", "content": "changed"}, user],
            [user],
            [{**user, "content": "injected prefix\n" + text}],
            [{**user, "content": split}],
        ]:
            response = await http.post(CHAT, json={"messages": messages, "stream": True})
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "ambiguous_pi_summary"
            assert "x-dots-request-id" not in response.headers
            assert "toy context" not in response.text
        assert not upstream.requests


async def test_pi_compaction_client_cannot_opt_into_empty_checkpoints():
    headers = {"X-Dots-Purpose": "compaction"}
    payload = {**CAPTURES["initial"], "metadata": {"pi_compaction": True}}
    async with http_connector() as (http, _, upstream):
        response = await http.post(CHAT, headers=headers, json=payload)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "pi_compaction_disabled"
        assert not upstream.requests


@pytest.mark.parametrize("mode", ["reject", "empty"])
async def test_pi_compaction_never_inferred_from_chat_length(mode):
    async with http_connector(pi_compaction=mode) as (http, _, upstream):
        for size in (15999, 16000, 16001):
            response = await http.post(CHAT, json=chat_payload("字" * size))
            assert response.status_code == (200 if size <= 16000 else 400)
        assert [len(m["text"]) for m in upstream.sent] == [15999, 16000]


async def test_pi_compaction_compatibility_keeps_chat_validation_and_ordinary_turns():
    payload = deepcopy(CAPTURES["initial"])
    system, user = payload["messages"]
    system["role"] = "developer"
    system["content"] = [{"type": "input_text", "text": system["content"]}]
    user["content"] = user["content"][0]["text"]
    async with http_connector(pi_compaction="empty") as (http, _, upstream):
        for headers, status in [
            ({"Authorization": ""}, 401),
            ({"Origin": "https://other.invalid"}, 403),
        ]:
            assert (await http.post(CHAT, headers=headers, json=payload)).status_code == status
        for option in [{"n": 2}, {"stream": 1}, {"stream_options": []}, {"model": "dots-image"}]:
            assert (await http.post(CHAT, json={**payload, **option})).status_code == 400
        assert (await http.post(CHAT, json=payload)).status_code == 200
        assert not upstream.requests
        real = chat_payload("actual user", tools=[{}])
        assert (await http.post(CHAT, json=real)).status_code == 200
        assert [m["text"] for m in upstream.sent] == ["actual user"]


@pytest.mark.parametrize("chat_images", [False, True])
@pytest.mark.parametrize("mode", ["reject", "empty"])
async def test_pi_compaction_budget_is_separate_from_chat_images(chat_images, mode):
    async with http_connector(chat_images=chat_images, pi_compaction=mode) as (http, _, upstream):
        summary = json.dumps(CAPTURES["initial"]).encode()
        ordinary = json.dumps(chat_payload("x")).encode()
        for size in [
            TEXT_LIMIT - 1,
            TEXT_LIMIT,
            TEXT_LIMIT + 1,
            PI_LIMIT - 1,
            PI_LIMIT,
            PI_LIMIT + 1,
        ]:
            response = await http.post(CHAT, content=summary.ljust(size))
            if mode == "empty":
                assert response.status_code == (200 if size <= PI_LIMIT else 413)
            else:
                assert response.status_code == (400 if size <= TEXT_LIMIT else 413)
            response = await http.post(CHAT, content=ordinary.ljust(size))
            assert response.status_code == (200 if size <= TEXT_LIMIT else 413)
        assert [r["text"] for r in upstream.sent] == ["x", "x"]


async def test_pi_compaction_chunked_limits_and_invalid_json():
    async def chunks():
        yield b"{" + b" " * TEXT_LIMIT
        yield b" " * (PI_LIMIT - TEXT_LIMIT)

    async with http_connector(pi_compaction="empty") as (http, _, upstream):
        assert (await http.post(CHAT, content=chunks())).status_code == 413
        assert (await http.post(CHAT, content=b"{" + b" " * TEXT_LIMIT)).status_code == 400
        assert not upstream.requests
