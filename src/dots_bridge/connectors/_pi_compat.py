"""Guard known Pi summary envelopes. These wire shapes do not authenticate Pi."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ._openai_protocol import ProtocolError

MAX_PI_SUMMARY_BYTES = 4 * 1024 * 1024

_SYSTEM = (
    "You are a context summarization assistant. Your task is to read a conversation "
    "between a user and an AI assistant, then produce a structured summary following "
    "the exact format specified.\n\nDo NOT continue the conversation. Do NOT respond "
    "to any questions in the conversation. ONLY output the structured summary."
)


def _single_text(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list) and len(content) == 1:
        part = content[0]
        if isinstance(part, dict) and part.get("type") in ("text", "input_text"):
            text = part.get("text")
            if isinstance(text, str):
                return text
    return None


def _text_parts(content: Any) -> Iterator[str]:
    parts = content if isinstance(content, list) else [content]
    for part in parts:
        text = part.get("text") if isinstance(part, dict) else part
        if isinstance(text, str):
            yield text


def _wrapped(text: str) -> bool:
    # Pi permits replacing branch instructions. Check the envelope, not the
    # wording of the instructions, when the dedicated system prompt is intact.
    for prefix, separator in (
        ("<conversation>\n", "\n</conversation>\n\n"),
        ("# Conversation\n", "\n\n# Instructions\n"),
    ):
        if text.startswith(prefix):
            end = text.find(separator, len(prefix))
            return end > len(prefix) and bool(text[end + len(separator) :].strip())
    return False


def _has_summary_markers(messages: list[Any]) -> bool:
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in ("system", "developer"):
            continue
        for text in _text_parts(message.get("content")):
            if (
                "You are a context summarization assistant." in text
                or "Do NOT respond to any questions in the conversation. ONLY output" in text
            ):
                return True

    # Proxies may remove the system prompt, add a prefix or split the text.
    # A quotation of a conversation alone is still a valid user request.
    wrapper = directive = False
    for text in _text_parts(messages[-1].get("content")):
        wrapper |= "<conversation>" in text or "# Conversation" in text
        directive |= any(
            instruction in text
            for instruction in (
                "Create a structured context checkpoint summary",
                "Update the existing structured summary with new information",
                "Create a structured summary of this conversation branch",
                "The messages above are earlier context from an ongoing conversation.",
            )
        )
    return wrapper and directive


def is_pi_summary(messages: Any) -> bool:
    """Return True only for the Pi 1.8 shape. Reject recognizable partial matches."""
    if not isinstance(messages, list) or not messages:
        return False
    last = messages[-1]
    if not isinstance(last, dict) or last.get("role") != "user":
        return False  # The regular final-turn check supplies the indexed error.

    text = _single_text(last.get("content"))
    first = messages[0]
    if (
        len(messages) == 2
        and isinstance(first, dict)
        and first.get("role") in ("system", "developer")
        and _single_text(first.get("content")) == _SYSTEM
        and text is not None
        and _wrapped(text)
    ):
        return True

    if _has_summary_markers(messages):
        raise ProtocolError(
            "Unrecognized Pi summary format. Handle compaction locally.",
            param="messages",
            code="ambiguous_pi_summary",
        )
    return False
