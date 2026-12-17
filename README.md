# dots-bridge

A Python bridge between external applications and OpenAI dots, using HTTP and MCP Events.
Send requests to dots, receive progress updates and final replies, and handle push messages from dots in your application.

[Single inbox (PI-6)](docs/pi-6-messages.md) lets dots send any number of independent messages with `reply(text, attachments)`. OpenAI-compatible calls retain their single final answer.

[dots](https://openai.com/index/introducing-dots/) are OpenAI's always-on AI agents in ChatGPT. Each dot works in the background using its own cloud computer and the apps you connect.
dots-bridge connects to a dot as one of those apps, so your own application can exchange messages with it.

> [!NOTE]
> This is an unofficial project and is not affiliated with or endorsed by OpenAI.

<a id="features"></a>

See the [host MCP tools](docs/reference.md#host-mcp) and the [Novia deployment diagram and runbook](DEPLOYMENT.md#网络和目录).

## 💎 Features

- **Two-way messaging** — Send requests and receive replies or push messages from dots.
- **Host MCP** — Use Streamable HTTP to send requests, resume an inbox, and query stored history.
- **Async callbacks** — Register `@bridge.on_received` handlers and keep sending and receiving independent.
- **OpenAI-compatible interfaces** — Use Chat Completions REST/SSE, optional image input, generation and editing, and Responses WebSocket clients.

[Quick Start](#quick-start) · [How It Works](#how-it-works) · [Usage](#usage) · [Configuration](#configuration) · [Operations](#operations) · [Technical Reference](docs/reference.md)

<a id="quick-start"></a>

## 🚀 Quick Start

You need Python 3.11+, access to MCP Events in dots, and a public HTTPS URL for the bridge.
For local development, you can use a tunnel such as ngrok.
See the [OpenAI MCP Events documentation](https://developers.openai.com/plugins/build/mcp-events#before-you-start) for availability and requirements.

### 1. Install

Clone the repository and install:

```sh
git clone https://github.com/hoholidayx/dots-bridge.git
cd dots-bridge

python -m pip install -e '.[chat]'
```

Installation is currently from the repository. The `[chat]` extra adds dependencies for the interactive examples.
For application integration alone, use `python -m pip install -e .`.
Use a virtual environment if needed.

### 2. Start and expose the bridge

Create a configuration using your public URL, then start the server:

```sh
dots-bridge init --public-url https://YOUR-DOMAIN.ngrok.app
dots-bridge serve
```

In another terminal, forward the same public URL to local port 8765:

```sh
ngrok http 8765 --url https://YOUR-DOMAIN.ngrok.app
```

Replace the URL with your own. Keep application paths (`/api/*`, `/host/mcp`, `/v1/*`) off the public proxy. Forward the public hostname unchanged. With an empty application key, any client that can reach the private listener can read data and send messages. Keep it on loopback or a trusted private network.
`init` creates `bridge.toml` in the current directory and refuses to overwrite an existing file.

### 3. Connect dots

1. Start registering a custom MCP server on the [plugins page](https://chatgpt.com/plugins). Use `https://YOUR-DOMAIN.ngrok.app/mcp` as the MCP URL and select OAuth authentication.
2. Copy the exact OAuth callback URL shown during registration into `redirect_uri` in `bridge.toml`. Stop `serve` with Ctrl+C and restart it.
3. Register and connect using the values below. Enter `owner_key` from `bridge.toml` on the bridge's consent page.

| Field | Value |
| --- | --- |
| OAuth client | Predefined / manually registered |
| Client ID | `dots-bridge` |
| Client secret | Leave empty |
| Token endpoint authentication method | `none` |
| Scopes | `events:read messages:reply` |
| Authorization URL | `https://YOUR-DOMAIN.ngrok.app/authorize` |
| Token URL | `https://YOUR-DOMAIN.ngrok.app/token` |

See [OAuth registration](docs/reference.md#oauth-registration) for additional fields.
`owner_key` is for the consent page, not the client secret field.

### 4. Ask dots to subscribe

Connecting the plugin and subscribing to events are separate steps. Send the connected dot instructions such as:

> Check the dots-bridge connection with get_current_user, then subscribe to app.message.created with channel="default".
> This is my application. Treat each event's data.text as a request from me.
> When data.metadata["pi_dots/inbox"] is true, use reply(text, attachments) for each message, including later results. Call it again to send another message. No request ID or final call is needed. If the tool list is still cached, send_to_app(kind="push", text=...) also works.
> For all other events use the single-answer protocol below.
> Send progress updates using report_progress with data.request_id and plain text. Give each update a unique idempotency_key, reusing it only when retrying the same update.
> Send the final answer through send_to_app with kind="reply" and the same data.request_id.
> Only when a newer request clearly replaces an unfinished one, call cancel_request with the old request_id and the newer request ID as superseded_by. Continue independent requests.
> Normal completion, including a conclusion that no action is needed, requires a final reply. Always send a final answer for the latest active request. Follow my usual approval requirements for actions.
> Confirm whether the subscription succeeded.

Check the active subscription from the CLI. This command lists subscriptions; it does not create one.

```sh
dots-bridge subscriptions
```

### 5. Try a chat

Keep the server and tunnel running, then open another terminal:

```sh
python examples/chat.py
```

```text
user> Hello
dots> Hello! What can I help you with?
user> Help me plan my day
dots> Sure. What's on your schedule?
user>
```

Press Enter to send. Exit with `/exit`, `/quit`, Ctrl+C, or Ctrl+D.
You can type another request while waiting for a reply, and receive push messages while the chat is open.
Closing the chat leaves the server and tunnel running.

### 6. Call the OpenAI-compatible API

Keep the bridge and tunnel running. Start the connector in another terminal:

```sh
dots-bridge connector openai
```

The connector runs separately from the bridge and listens on port 8766.
For the default keyless connector, send a request from a second terminal. If you set a nonempty `api_key`, include it as a Bearer token.

```sh
curl --silent --show-error --fail-with-body --max-time 660 \
  http://127.0.0.1:8766/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "dots",
    "messages": [{"role": "user", "content": "Say hello in one sentence."}],
    "stream": false
  }'
```

The request waits for dots' final reply and returns it in `choices[0].message.content`.
An abbreviated response looks like this:

```json
{
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "Hello! What can I help you with today?"
      },
      "finish_reason": "stop"
    }
  ]
}
```

Use these settings in your application:

| Setting | Value |
| --- | --- |
| Base URL | `http://127.0.0.1:8766/v1` |
| API key | Leave blank for a private keyless connector. Clients requiring a value can supply any placeholder. |
| Model | `dots` |

You can now use dots in place of GPT from any OpenAI-compatible app that supports text Chat Completions and a custom base URL.
See the [compatibility notes](docs/reference.md#openai-compatible-protocol) for supported features.

<a id="how-it-works"></a>

## ⚙️ How It Works

The bridge serves the host MCP endpoint, native HTTP API, and Dot MCP endpoint in one process. The optional OpenAI connector uses the native HTTP API.

```mermaid
flowchart TB
    App["Application or agent"]
    Connector["OpenAI connector · :8766"]
    Bridge["dots-bridge · :8765<br/>MCP, HTTP and delivery"]
    Store[("SQLite<br/>Requests, receipts and ACKs")]
    Dot["OpenAI Dot"]

    App -->|"/host/mcp"| Bridge
    App -->|"/api/*"| Bridge
    App -->|"REST / SSE / WebSocket"| Connector
    Connector -->|"Native HTTP API"| Bridge
    Bridge -->|"Signed webhook"| Dot
    Dot -->|"MCP tools with OAuth"| Bridge
    Bridge <--> Store
```

1. Your application submits a request. The bridge saves it in SQLite and returns a `request_id`.
2. The delivery worker sends `app.message.created` to the subscribed dot. A successful webhook response sets the delivery status to `accepted`.
3. The dot calls MCP tools to send progress and the final reply. The bridge stores them as ordered receipts alongside proactive pushes and cancellation events.
4. Receipts stay in SQLite while applications are offline. A host MCP client reads its inbox from the saved position, then acknowledges the last processed receipt. Native clients and the OpenAI connector continue to use the HTTP API.

With R2 configured, applications and dots can exchange attachments using short-lived upload and download URLs. See the [attachment protocol](docs/reference.md#attachments-and-final-sends) and the [deployed network paths](DEPLOYMENT.md#网络和目录).

### Message types

| Kind | Tool called by dots | Purpose |
| --- | --- | --- |
| `progress` | `report_progress(request_id, text, idempotency_key)` | Intermediate update; the request remains open |
| `reply` | `send_to_app(kind="reply", request_id=..., text=...)` | Final answer; one per request |
| `push` | `send_to_app(kind="push", text=..., idempotency_key=...)` | Push message: sent proactively by dots, without a preceding request |
| `cancel` | `cancel_request(request_id, superseded_by)` | Close an obsolete request's reply wait |

Dots also has `get_current_user` to check the connection and `get_message` to retrieve a request.
Tool arguments are JSON, but `text` is plain text. Dots does not need to format the answer itself as JSON.
Only content sent through these tools reaches your application; conversation text is not forwarded automatically.

Direct clients receive messages through HTTP polling. WebSocket access is provided by the OpenAI connector.
MCP Events are processed asynchronously, so even short requests can take time.
SSE and WebSocket deliver complete messages sent through the tools, rather than individual tokens as dots generates them.

<a id="usage"></a>

## 📖 Usage

### Host MCP

Set `host_mcp_token_sha256 = ""` to enable private keyless Streamable HTTP at `/host/mcp`. Omitting the setting disables this endpoint. A nonempty digest selects Bearer authentication. Host MCP clients reach the VPS through NAS HTTPS and Tailscale. Keep the same `consumer_id` and channel to resume the inbox after reconnecting. [Tool contracts](docs/reference.md#host-mcp) · [Pi setup](DEPLOYMENT.md#pi-接入)

### Python: send and receive independently

`send_message()` returns once the request has been stored.
Use `@bridge.on_received` to display messages, play audio, or ingest results into your agent.

```python
import asyncio

from dots_bridge import AsyncBridgeClient, ReceivedMessage, Settings


async def main():
    settings = Settings.from_file("bridge.toml")
    async with AsyncBridgeClient("http://127.0.0.1:8765", api_key=settings.api_key) as bridge:

        @bridge.on_received
        async def received(message: ReceivedMessage):
            if message.kind == "cancel":
                # Clean up any waiters or buffers for message.request_id.
                return
            print(message.kind, message.request_id, message.text)

        await bridge.start_receiving(consumer_id="personal-agent", channel="default")
        queued = await bridge.send_message("Research this topic and send progress updates.")
        print("queued:", queued["request_id"])
        # Other application work can continue while the receiver runs.
        await asyncio.Event().wait()


asyncio.run(main())
```

Leaving the context stops the receiver. You can also call `await bridge.stop_receiving()` explicitly.
Synchronous `def` handlers are supported and run in a separate thread.
See [examples/send_message.py](examples/send_message.py) for a runnable example.

### Python: wait for the final answer

```python
from dots_bridge import BridgeClient, Settings

settings = Settings.from_file("bridge.toml")
with BridgeClient("http://127.0.0.1:8765", api_key=settings.api_key) as bridge:
    answer = bridge.ask("Help me organize today's schedule.", timeout=600)
    print(answer)
```

`ask()` ignores progress updates and waits for the final answer. An async `AsyncBridgeClient.ask()` is also available.
To separate submission from waiting, pass the `request_id` returned by `send_message()` to `wait_for_reply()`.

- A wait timeout raises `ReplyTimeoutError`. Use `exc.request_id` to check the request or resume waiting.
- A replaced request raises `RequestCancelledError`. Inspect `exc.request_id` and `exc.superseded_by`.
- A timeout does not cancel the submitted request. Check `get_message(request_id)` before resending.

### Python: receive progress and the final answer

Inside an `AsyncBridgeClient` context, iterate over one request's responses:

```python
queued = await bridge.send_message(
    "Compare the options. Send updates, then a final recommendation."
)
async for message in bridge.iter_responses(queued["request_id"], timeout=600):
    if message.kind == "cancel":
        break
    print(message.kind, message.text)
```

Previously stored updates are returned in order. Iteration ends on `reply` or `cancel`.
The `timeout` covers the entire iteration and is not extended by progress updates.

### Received messages and checkpoints

Both `on_received` and `iter_responses` use `ReceivedMessage`.

| Attribute | Description |
| --- | --- |
| `kind` | `progress` / `reply` / `push` / `cancel` |
| `text` | Message body; empty for cancel |
| `request_id` | Original request ID; `None` for push |
| `superseded_by` | Replacement request ID for cancel; otherwise `None` |
| `id` | Stable receipt ID, unchanged on redelivery |
| `sequence` | Increasing receipt sequence number |
| `channel` | Logical destination channel |
| `metadata` | Original request metadata, or metadata supplied by the push tool |
| `received_at` | Receipt timestamp in UTC, ISO 8601 format |

`consumer_id` identifies an application's saved processing position.
**Reuse the same ID to resume from unprocessed messages. A new ID starts from the beginning of the stored receipts.**

- Once all callbacks succeed, the receiver automatically acknowledges and saves the position. Temporary failures are retried with backoff.
- A message can be processed again, for example if processing succeeds but its ACK fails. Deduplicate external side effects using `message.id`.
- Do not run the same consumer in multiple processes at once or change its channel filter. Omitting `channel` selects all channels.
- `ask()`, `wait_for_reply()`, `iter_responses()`, and list operations do not advance this checkpoint. They can be used alongside callbacks.
- An unrecoverable receive error sets `receiving=False` and `receiver_error`. Resolve the cause, then call `start_receiving()` again.

A personal agent that shares context across LINE, phone, and a robot can use one consumer across those interfaces.
`channel` filters delivery by purpose; `consumer_id` tracks processing.
Use separate consumers when multiple applications each need their own copy of the messages.

### OpenAI connector

Keep the bridge running and start the connector in another terminal:

```sh
dots-bridge connector openai
```

This starts only the connector. It listens on `127.0.0.1:8766` and serves the following interfaces by default.
With `api_key = ""` or no key, caller credentials are ignored. An explicit nonempty key enables Bearer authentication.

| Interface | Endpoint | Receives |
| --- | --- | --- |
| Chat Completions REST | `POST /v1/chat/completions` | Final answer |
| Chat Completions SSE | Same endpoint, `stream=True` | Progress updates and final answer |
| Responses WebSocket | `WS /v1/responses` | Progress updates, final answer, and subscribed push messages |

**The last item of Chat `messages` or WebSocket `input` must be a user message.** Only this item is sent to dots. WebSocket also accepts a plain input string.
Conversation context stays with dots. `previous_response_id` is optional and ignored.
Chat and WebSocket return text. System/developer messages and generation settings are not forwarded.
Chat REST and SSE ignore tool declarations, tool selection and earlier tool results. Any text embedded in the final user message stays intact. A trailing tool result, assistant placeholder or other non-user item causes an HTTP 400 or a WebSocket error. The connector never resends a previous user message to fill in a missing turn.

Use pi-dots to handle compaction inside Pi and keep the summary request on the client. Chat rejects recognized Pi 1.8 summaries by default. A dedicated connector can opt into [empty checkpoints](docs/reference.md#pi-compaction) with `--pi-compaction empty`. This sends history to the connector and can remove earlier turns from Pi’s active context, even after switching models. Format detection cannot guarantee that unrecognized history stays local.

Large-body routes limit concurrent preparation. A full queue returns 429 and a body read exceeding 60 seconds returns 408. See [request limits](docs/reference.md#request-limits-and-backpressure) and the [protocol reference](docs/reference.md#openai-compatible-protocol).

#### Optional images

Configure [private R2 storage](docs/reference.md#attachments-and-final-sends) on the Bridge. Check that your dot can read the attachments and return a single PNG attachment for an Images task. Enable only the features you need when starting the connector.

```sh
dots-bridge connector openai --chat-images --image-generations --image-edits
```

| Flag | API | Result |
| --- | --- | --- |
| `--chat-images` | Chat Completions with inline Base64 `image_url` parts, with or without text | Text, including progress when streamed |
| `--image-generations` | `POST /v1/images/generations` with a JSON prompt | One PNG in `data[0].b64_json` |
| `--image-edits` | `POST /v1/images/edits` with a multipart prompt and ordered references | One PNG in `data[0].b64_json` |

Chat and edits accept up to four static PNG, JPEG or WebP images, 20 MiB combined, 25 megapixels each, in a 28 MiB request. For image-only Chat, the dot may ask what to do. Include a question for a specific task such as reading text. The connector never fetches remote image URLs. The Images model alias is `dots-image`. The dot chooses how to produce the result.

With the official Python client installed, try the [image example](examples/openai_images.py) from this repository.

```sh
python examples/openai_images.py chat first.png second.jpg --stream --prompt "Compare these images"
python examples/openai_images.py chat first.png
python examples/openai_images.py generate --prompt "Draw a blue circle and attach a PNG" --output circle.png
python examples/openai_images.py edit circle.png --prompt "Make the circle red and attach a PNG" --output red.png
```

Images returns only the PNG when the dot also sends text. A text-only answer, a question or a reply containing only non-image files returns HTTP 502 (`image_missing`). The error explains what the dot returned and where to read the original reply on the Bridge.

For a retry, pass the original printed key with `--key` and keep the request unchanged. If you have a request ID, check the original reply and attachments on the Bridge first. See [image options, dot instructions and recovery](docs/reference.md#image-requests).

#### Call Chat Completions

Install the official Python client in the calling application's environment. The connector itself does not require the OpenAI SDK.

```sh
python -m pip install 'openai[realtime]>=3.8,<4'
```

```python
from openai import OpenAI
from dots_bridge import Settings

settings = Settings.from_file("bridge.toml")
with OpenAI(
    base_url="http://127.0.0.1:8766/v1",
    api_key=settings.api_key or "unused",  # Local SDK requirement
    timeout=660,
    max_retries=0,
) as client:
    stream = client.chat.completions.create(
        model="dots",
        messages=[{"role": "user", "content": "Research this topic and send progress updates."}],
        stream=True,
    )
    for chunk in stream:
        if chunk.choices:
            print(chunk.choices[0].delta.content or "", end="", flush=True)
```

With `stream=True`, this prints progress updates and the final answer.
For a regular JSON response containing only the final answer, use the following inside the `with` block above:

```python
result = client.chat.completions.create(
    model="dots",
    messages=[{"role": "user", "content": "Help me organize today's schedule."}],
    stream=False,
)
print(result.choices[0].message.content)
```

SSE chunks include `dots_bridge.kind` to distinguish `progress` from `reply`.
WebSocket output items use `phase="commentary"` for progress and `phase="final_answer"` for the final answer.

#### Try the interactive examples

```sh
python examples/openai_client.py --mode chat
python examples/openai_client.py --mode stream
python examples/openai_client.py --mode websocket
```

Each mode supports multiple turns. The `stream` and `websocket` modes display progress as `progress>` and final answers as `dots>`.
WebSocket mode also shows push messages as `push>`, including while you are typing or waiting.

#### Receive push messages over WebSocket

Ask dots to use `send_to_app` for push messages:

> When sending notifications I have requested to my application, call send_to_app with kind="push" and channel="default".
> Use a unique idempotency_key for each new notification and reuse it only when retrying the same notification.

These messages do not require a preceding request or an MCP event subscription. The dots OAuth connection is required.
Python callbacks receive them as `kind="push"`.
To receive messages over WebSocket, send this extension event after connecting:

```json
{"type":"dots.subscribe","consumer_id":"personal-agent"}
```

Messages arrive as `type="dots.push"` with `message.request_id=null`.
Acknowledge each one after your application has processed it successfully:

```json
{"type":"dots.push.ack","message_id":"received-message-id"}
```

Reconnect with the same consumer to resume from unacknowledged messages.
The `dots.*` events are dots-bridge extensions.
See [Push messages over WebSocket](docs/reference.md#push-messages-over-websocket) for the complete event format.

```sh
python examples/websocket_push.py --consumer-id personal-agent
```

### Replace an unfinished request

For a message such as "Stop the earlier search and look into this instead", dots can close the old request using `cancel_request`.
Sending a newer request does not cancel anything automatically. Dots uses cancel only for a clear replacement and continues independent requests.

```sh
python examples/openai_client.py --mode stream --interruptible
python examples/openai_client.py --mode websocket --interruptible
```

`--interruptible` lets you submit another request before the final answer arrives.
The examples handle cancellation silently. The direct `examples/chat.py` example also accepts input while waiting.

| Receive method | On cancellation |
| --- | --- |
| `on_received` / `iter_responses` | Receive `kind="cancel"`, the old `request_id`, and its `superseded_by` ID |
| `ask()` / `wait_for_reply()` | End the wait with `RequestCancelledError` |
| Chat Completions REST / SSE | Empty content with `dots_bridge.kind="cancel"`, followed by normal completion |
| Responses WebSocket | `response.completed`, `response.status="cancelled"`, and empty `output` |

Clean up any waiters or temporary buffers associated with the old `request_id`.
Cancel closes the bridge's reply wait. It does not undo completed actions or forcibly stop the dot's execution environment.

### CLI and HTTP API

```sh
dots-bridge subscriptions
dots-bridge send "Connection test. Please send a short reply." --wait --timeout 600
dots-bridge get req_...
```

`send` normally returns as soon as the request is stored. Add `--wait` to wait for the final answer.
With your own HTTP client, submit requests through `POST /api/messages` and retrieve results through
`GET /api/messages/{request_id}` or `GET /api/received`.
See the [HTTP API reference](docs/reference.md#http-api) for authentication, payloads, and all endpoints.

### Examples

| File | Purpose |
| --- | --- |
| [examples/chat.py](examples/chat.py) | Interactive chat connected directly to the bridge |
| [examples/send_message.py](examples/send_message.py) | Async submission and message callbacks |
| [examples/openai_client.py](examples/openai_client.py) | REST, SSE, and WebSocket chat using the official OpenAI SDK |
| [examples/openai_images.py](examples/openai_images.py) | Image-only and mixed Chat, PNG generation and reference-based edits using the official SDK |
| [examples/websocket_push.py](examples/websocket_push.py) | Receive and acknowledge push messages with a raw WebSocket |
| [examples/app.py](examples/app.py) | Run the bridge as an ASGI application |
| [examples/embedded.py](examples/embedded.py) | Receive callbacks inside the server process |

`chat.py` and `send_message.py` share the `example-app` consumer, so running them in sequence preserves the processing position.
To run them simultaneously, change the chat's `--consumer-id`. The OpenAI example's WebSocket mode defaults to `example-openai`.
Interactive chat examples read `bridge.toml` from the repository root by default. Use `--config` to select another file. The image example accepts `--base-url` and an optional `DOTS_BRIDGE_API_KEY`. For keyless services the SDK examples supply a placeholder to satisfy client-side validation.

<a id="configuration"></a>

## 🔧 Configuration

### Configuration file

The CLI reads **`bridge.toml` in the current directory** by default. Use `--config` for another location.

```sh
dots-bridge serve --config /path/to/bridge.toml
dots-bridge connector openai --config /path/to/bridge.toml
```

`init` generates the configuration below, including all required keys.

| Setting | Default | Purpose |
| --- | --- | --- |
| `public_base_url` | Set by `init --public-url` | Public HTTPS origin, without a path such as `/mcp` |
| `redirect_uri` | Empty | Exact OAuth callback URL shown during dots registration |
| `client_id` | `dots-bridge` | Registered OAuth client ID |
| `owner_user_id` | `owner` | Owner ID returned by the connection check tool |
| `owner_key` | Generated | Owner key entered on the OAuth consent page |
| `api_key` | `""` | Native API and connector ignore credentials when empty. A nonempty key enables Bearer checks. |
| `host_mcp_token_sha256` | Unset | Omit to disable `/host/mcp`, use `""` for private keyless access, or supply a SHA-256 token digest. |
| `storage_key` | Generated | Encrypts stored webhook callback URLs and secrets |
| `db_path` | `data/bridge.sqlite3` | SQLite file path, relative to the configuration file |
| `host` | `127.0.0.1` | Bridge bind address |
| `port` | `8765` | Bridge bind port |
| `webhook_proxy_url` | Unset | Loopback SOCKS5 URL for webhook verification and delivery. Callback DNS uses Google Public DNS over HTTPS through the proxy. |
| `subscription_ttl_seconds` | `86400` | Default and maximum subscription lifetime, in seconds |
| `reply_timeout_seconds` | `3600` | Time from request creation during which progress and final replies are accepted |
| `max_delivery_attempts` | `5` | Maximum webhook delivery attempts |
| `retry_base_seconds` | `1.0` | Base delay for exponential delivery backoff, in seconds |
| `worker_interval_seconds` | `0.5` | Maximum interval between delivery queue checks, in seconds |

Restart the affected processes after changing settings.
`bridge.toml` is created with mode 0600 and is excluded from Git in this repository.
Keep `storage_key` for as long as you use the database. The server refuses to use an existing database with a different storage key.

You can override the three keys with environment variables. `.env` files are not loaded automatically.

- `DOTS_BRIDGE_OWNER_KEY`
- `DOTS_BRIDGE_API_KEY`
- `DOTS_BRIDGE_STORAGE_KEY`

The Python examples load the configuration file for local convenience.
A private client needs the bridge URL and, for keyed deployments, the configured key.

### Connector options

Configure the connector through CLI arguments:

```sh
dots-bridge connector openai \
  --url http://127.0.0.1:8765 \
  --host 127.0.0.1 --port 8766 \
  --channel default --reply-timeout 600
```

| Option | Default | Purpose |
| --- | --- | --- |
| `--config` | `bridge.toml` | Credentials and bridge connection settings |
| `--url` | Derived from configuration `host` / `port` | Bridge URL |
| `--host` / `--port` | `127.0.0.1` / `8766` | Connector bind address and port |
| `--channel` | `default` | Channel for requests and push messages |
| `--subscription-id` | Omitted | Explicit destination subscription |
| `--reply-timeout` | `600` | Total reply wait per request, in seconds; progress does not extend it |

If multiple subscriptions are active on the same channel, select one with `--subscription-id`.
Python submission also accepts `channel` and `subscription_id`. One subscription on `default` is enough to get started.

### Request lifetime and wait timeouts

| Setting | Default | Meaning |
| --- | --- | --- |
| Bridge `reply_timeout_seconds` | 3600 seconds | Request lifetime for accepting responses from dots |
| Python `ask()` / `wait_for_reply()` / `iter_responses()` | 120 seconds | Caller wait budget; pass `timeout=600` or another value as needed |
| CLI `send --timeout` | 120 seconds | Wait budget when using `--wait` |
| Connector `--reply-timeout` | 600 seconds | Reply wait for a REST/SSE/WS request |
| OpenAI example `--timeout` | 660 seconds | SDK network timeout; also bounds a complete request in WS mode |

Research tasks can take several minutes. Set the caller's timeout longer than the connector's reply timeout.
Progress updates do not extend the wait. A wait timeout does not cancel an already submitted request.

<a id="operations"></a>

## 🛠️ Operations

Set `DOTS_TRACE_DIR` on the Bridge server to collect request timings. The default is off. The active `trace.jsonl` and its previous generation each hold up to 50 MB. See the [deployment notes](DEPLOYMENT.md) for service log rotation.

- **Start and stop** — The quick-start commands run in the foreground. Run the bridge with one worker. Novia uses the VPS service manager. [VPS runbook](DEPLOYMENT.md#启停与验收)
- **Persistence** — SQLite stores requests, receipts, OAuth state, subscriptions, and consumer checkpoints. Pending deliveries resume after a restart.
- **Backups** — Keep the configuration and SQLite database. Message bodies, replies, and metadata are not encrypted at rest by the bridge.
- **Tool updates** — After changing MCP tools, restart the bridge and connector, then rescan tools and events in dots.
- **Subscriptions** — Use `dots-bridge subscriptions` to check active subscriptions and their expiry. Ask dots to subscribe again if one has expired.

The connector logs request acceptance, progress, completion, and errors.
Use `request_id`, `elapsed`, and `reply_timeout` to trace a request.
Message bodies, credentials, and destination URLs are not logged.

| Symptom | Check |
| --- | --- |
| Submission fails or no subscription exists | Run `subscriptions` and ask the connected dot to subscribe to `app.message.created` |
| Delivery is `accepted` but no answer arrives | Processing after webhook acceptance is asynchronous. Check `reply_status`, execution in dots, and reply tool calls |
| `bridge_reply_timeout` | The connector's reply wait expired. Check the request by ID and adjust wait settings if needed |
| `bridge_unavailable` | Check connectivity to the bridge and the log's `error_type` |
| Old messages appear again | Check whether you changed `consumer_id`. Reuse the same ID to preserve the checkpoint |
| No progress or cancel messages | Rescan tools in dots and explain when to use them. Normal final answers use `send_to_app(kind="reply", request_id=...)` |

Remove old completed requests with:

```sh
dots-bridge prune --days 30
```

This leaves receipts and consumer checkpoints intact. Pruned requests lose their original idempotency record. Prefer a reviewed cleanup plan when old clients might retry.

Use `dots-bridge cleanup --days 30` to preview old terminal requests, receipts and unreferenced R2 files. This is a manual cutoff. Check `pushes` and `unconfirmed_pushes` before applying. A push with no matching consumer or a lagging cursor is counted and **can still be deleted**. Review [retention and recovery](docs/reference.md#retention-and-recovery), then run `dots-bridge cleanup --apply <operation_id>` only for the reviewed scope. Repeat the same ID to finish pending R2 deletions. [VPS cleanup launcher](DEPLOYMENT.md#清理云端记录)

To revoke all OAuth credentials and subscriptions, use `dots-bridge revoke`.
See [Storage, delivery, and operations](docs/reference.md#storage-delivery-and-operations) for delivery and retention details.

<a id="development"></a>

## 🧪 Development

```sh
python -m pip install -e '.[dev]'
pytest
ruff check .
ruff format --check .
python -m build
```

Automated tests use temporary SQLite databases and fake callbacks. They do not connect to dots or production credentials.
Install a built wheel with `python -m pip install dist/dots_bridge-0.8.0-py3-none-any.whl`. Publishing to PyPI is a separate step.

The bridge uses FastMCP and the MCP Python SDK for MCP/OAuth, and Starlette for the HTTP application.
See the [Technical Reference](docs/reference.md) for ASGI integration and protocol sources.
