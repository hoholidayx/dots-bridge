# Technical reference

[Back to README](../README.md)

Details on OAuth registration, the OpenAI-compatible protocol, the HTTP API, storage, and delivery.
For your first connection, start with the [Quick Start](../README.md#quick-start).
Run the command examples from the repository root.

<a id="oauth-registration"></a>

## 🔐 OAuth registration

Replace `https://YOUR-DOMAIN.ngrok.app` below with your configured `public_base_url`.
The MCP URL is `https://YOUR-DOMAIN.ngrok.app/mcp`.
Set `redirect_uri` to the exact OAuth callback URL shown on the registration screen.

| Registration field | Value |
| --- | --- |
| Client registration | User-defined, preregistered OAuth client |
| Client ID | `dots-bridge` (must match the configured `client_id`) |
| Client secret | Leave blank |
| Token endpoint authentication method | `none` |
| Default scopes | `events:read messages:reply` |
| Authorization URL | `https://YOUR-DOMAIN.ngrok.app/authorize` |
| Token URL | `https://YOUR-DOMAIN.ngrok.app/token` |
| Authorization server base URL | `https://YOUR-DOMAIN.ngrok.app` |
| Resource identifier | `https://YOUR-DOMAIN.ngrok.app/mcp` |
| DCR, CIMD, OIDC | Not used |

Do not use `owner_key` as the OAuth client secret.
dots supplies the callback URL and Webhook secret to the server when subscribing.
You do not need to register your public ngrok URL manually as an event delivery destination.

The published listing includes the `app.message.created` event and these tools:
`get_current_user`, `get_message`, `reply`, `respond_sync`,
`request_artifact_upload`, and `get_artifact_download`.
Rescan the tools in dots after changing tools or events.
Connecting the plugin and subscribing to events are separate steps.

<a id="openai-compatible-protocol"></a>

## 🔌 OpenAI-compatible protocol

### Supported behavior

- Chat supports text and optional inline image input. WebSocket supports text. **The final item** of Chat `messages` or array-form Responses `input` must have `role: user`. For Responses its `type` must be `message` or omitted. Only that item is forwarded. WebSocket also accepts a plain `input` string.
- A trailing tool result, assistant message, placeholder, `function_call_output` or malformed final item never triggers a search for an earlier user turn. Chat returns HTTP 400 before starting SSE. WebSocket emits an `error` event and accepts the next request. The error identifies the offending item or field. No attachment upload, bridge request or receipt is created.
- Earlier history, system/developer messages, `instructions`, `previous_response_id`, and incoming `response_id` values are neither forwarded nor restored. dots maintains the conversation context.
- Chat model names reach the same dot. The name `dots-image` is reserved for Images. Chat settings such as temperature and token limits are ignored.
- Chat REST and SSE ignore `tools`, `tool_choice`, `parallel_tool_calls`, `functions` and `function_call`, including forced choices. Tool declarations and historical tool results are never forwarded. Clients may keep tools enabled when submitting a new user turn. The connector neither executes client tools nor emits tool calls. Responses WebSocket retains its existing restrictions on client tools.
- Chat preserves all text within the selected user message, including any prefix inserted by the host. A client needing the original typed text must verify it before submission. The connector cannot detect a new turn from a repeated transcript. For retries, reuse the same idempotency key.
- Audio, generic files, structured output, multiple choices, warmup, steering, the Responses HTTP API, and retrieval of stored Responses are unsupported.
- WebSocket supports replies to `response.create` and push messages through the custom `dots.subscribe` extension. Push messages are separate from Responses completion events and require an explicit client ACK to mark them as processed.
- Regular REST returns only the final answer. SSE and Responses WebSocket also return progress updates. Progress does not complete a request; a final answer or cancellation closes it.
- Requests already sent to dots continue after a disconnect or wait timeout. You can check their status using the HTTP response's `X-Dots-Request-ID` header, an error's `request_id`, or `metadata.dots_bridge_request_id` in WebSocket completion/failure responses.
- The connector does not automatically resend requests. HTTP errors include `x-should-retry: false` for the official SDK. To avoid resending after a disconnect, disable automatic retries in your client. For HTTP, you can also retry with the same `Idempotency-Key` header (up to 128 characters).
- Ordinary text requests and WebSocket messages are limited to 300 KiB. The final user text or prompt is limited to 16,000 Unicode code points. WebSocket accepts up to 16 queued requests in addition to the one being processed. Cross-origin browser access is not allowed.

For direct use from Python, `dots_bridge.connectors.create_openai_connector(bridge_url, api_key=...)` returns a Starlette app.
Serving the connector requires neither the OpenAI SDK nor an OpenAI API key.
The protocol follows the official [Chat Completions streaming specification](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events) and [Responses WebSocket specification](https://developers.openai.com/api/docs/guides/websocket-mode).

### Request limits and backpressure

By default the private connector ignores Authorization and Origin on HTTP and WebSocket connections. A nonempty `api_key` enables Bearer and Origin checks. HTTP checks the idempotency header before reading the body. A malformed `Content-Length` returns 400. Both the declared length and the bytes received, including chunked input, must fit the route limit. The 60-second body deadline starts after admission and covers the whole read, independently of the Dot reply timeout.

| Request | Hard limit before parsing | Validation after parsing |
| --- | --- | --- |
| Chat, default | 300 KiB | Ordinary text only. The Pi policy below applies. |
| Chat, `--pi-compaction empty` without images | 4 MiB | Only a recognized summary can exceed 300 KiB. |
| Chat, `--chat-images` | 28 MiB | Inline image data, even in history, permits the larger budget. Text and summary limits still apply to their respective formats. |
| Image generation / multipart edit | 300 KiB / 28 MiB | [Image validation](#image-requests) applies before upload. |
| Responses WebSocket | 300 KiB per UTF-8 message | Independent of HTTP settings. A server frame limit may close the connection before the app sees an oversize message. |

A route allowing large Chat bodies reserves capacity **before reading**, even for a small request. With Chat images enabled, Chat and edit inputs share two slots with image result processing. Without Chat images, the 4 MiB Pi compatibility route has its own two slots. Each pool admits at most two additional input waiters for up to one second. Text-only 300 KiB routes use no preparation slot. A slot covers reading, parsing, image preparation and input upload, then releases before submission or waiting for Dot. Cancellation waits for any active CPU worker to finish. Image results use the remaining reply deadline.

- Invalid JSON, non-object JSON and invalid Chat parameters within the hard limit return 400. When provided, `stream_options.include_usage` must be boolean. A final user text over 16,000 code points is a validation error. A valid request above its byte budget returns 413.
- Read deadline expiry returns 408 `request_timeout`. Full queues and expired admission waits return 429 `rate_limit_exceeded`. A disconnect during reading is recorded as `client_disconnected` and the peer may see no response. These failures create no Bridge request or upload and the HTTP error carries `x-should-retry: false`. A timeout after submission is a different case. Check the original request ID before retrying.

### Pi compaction

Prefer pi-dots on the client. Its local compaction hook can complete a checkpoint without sending any summary request. With no hook, the gateway and connector receive the transcript. Chat REST and SSE apply the following server policy after request admission.

| Connector setting | Recognized Pi 1.8 summary | Maximum summary body |
| --- | --- | --- |
| `--pi-compaction reject` (default) | HTTP 400 with `pi_compaction_disabled` | 300 KiB |
| `--pi-compaction empty` (dedicated instance only) | After option checks, HTTP 200 with empty assistant text and a normal stop. SSE ends with `[DONE]`. | 4 MiB |

The Python factory takes `pi_compaction="reject"` or `pi_compaction="empty"`. Client headers and metadata cannot enable empty checkpoints. A recognized request above the applicable budget returns 413. Ordinary text and WebSocket budgets stay at 300 KiB. Enabling inline Chat images does not increase the summary budget.

A match requires exactly two messages. The first is the Pi 1.8 summarizer prompt in the system or developer role. The second is a user message with a conversation block or split-turn headings, followed by instructions. Each must be a string or a single text part. Recognizable partial matches, such as an extra message with the dedicated system prompt, return 400 with `ambiguous_pi_summary` in either mode. A quoted conversation block alone does not trigger the guard. Neither a rejected request nor an empty checkpoint creates a dot request, attachment, receipt or `X-Dots-Request-ID`.

**An empty checkpoint can truncate Pi’s active context.** The original JSONL can remain on disk while a model selected later only sees the retained tail. Keep this option off on shared connectors. The guard recognizes [specific wire formats](../tests/fixtures/pi-1.8/chat.json). Identical ordinary prompts can match, and unrecognized formats can reach dots as normal turns. Where transcript privacy is required, verify local handling before enabling the route.

### Image requests

All three flags default to off. The corresponding `create_openai_connector` keywords are `chat_images`, `image_generations` and `image_edits`. Each Images route is registered separately. Enabling either adds `dots-image` to `GET /v1/models`. Disabled routes return 404. The same optional authentication, channel and subscription apply. See the [SDK example](../examples/openai_images.py).

| Enabled by | Request format | Behavior |
| --- | --- | --- |
| `--chat-images` | `POST /v1/chat/completions`, final user content array with `{"type":"image_url","image_url":{"url":"data:image/png;base64,..."}}` | Optional text parts joined with newlines. Image-only requests forward empty text. REST and SSE return text. |
| `--image-generations` | `POST /v1/images/generations`, JSON with nonblank `prompt` | Wait for the original final reply and return one verified PNG. |
| `--image-edits` | `POST /v1/images/edits`, multipart with nonblank `prompt` and one to four files under `image` or `image[]` | Preserve reference order. Do not mix field names or repeat scalar options. |

Chat accepts `detail` values `auto`, `low` and `high` for compatibility. They have no effect. The Bridge stores text and ordered attachments separately, so refer to images by number when relative placement matters. Earlier images count toward the body limit but are never decoded or uploaded. Remote URLs, file paths and animation are rejected.

Images accepts only these optional values, which also serve as defaults. Multipart sends the corresponding string values.

```json
{"model":"dots-image","n":1,"stream":false,"size":"auto","quality":"auto","output_format":"png","response_format":"b64_json"}
```

Fixed sizes, masks, partial images, result URLs and other unsupported options return 400 before upload. Success returns `{"created":<Unix seconds>,"data":[{"b64_json":"<Base64 PNG>"}]}` and an `X-Dots-Request-ID` header. Both generation and editing check only the final `reply_artifact_ids` for this request. A reference ID cannot serve as an output. For mixed replies, the connector returns the single verified PNG and omits the accompanying text, recognized text/JSON/PDF files, progress and pushes. Use [native attachment retrieval](#attachments-and-final-sends) to read the full reply. Chat returns a retrieval hint when the final reply has only attachments.

A question, Markdown image link or Base64 string in the reply body cannot substitute for an attachment. If the Dot sends no image, HTTP 502 with `error.code="image_missing"` distinguishes text-only replies, non-image attachments and empty replies in `error.message`. The message directs the caller to the original Bridge reply without copying its contents into client exceptions. Use `error.request_id` or `X-Dots-Request-ID` to inspect it. Multiple PNGs, invalid images and download failures have separate error codes.

**Limits and storage.** Enable private R2 on the Bridge. A Chat body containing images or an edit body may be up to 28 MiB including history and multipart overhead. A generation body may be up to 300 KiB. Inputs share 20 MiB across at most four static PNG, JPEG or WebP images. Each image is limited to 25 million pixels. The connector checks the entire batch before uploading the original bytes. It processes at most two image preparation or result retrieval operations concurrently per app instance. Waiting for a dot releases the slot. Result downloads run sequentially per request, up to four attachments of 20 MiB each. Signed transfers use the Bridge's R2 HTTPS grants without redirects or Bridge credentials.

**Dot setup.** Check `metadata.protocol` in the event or via `get_message(request_id)`. For `chat.completions`, read the attachments in order, even if the text is empty. For `images.generations` and `images.edits`, create one PNG, upload it as a new attachment and send a final `respond_sync(request_id=..., attachments=[...])`. If the task fails, give the reason in the final reply. The connector forwards the original prompt unchanged. The model alias does not select a particular generator.

**Retries and errors.** Use a distinct `Idempotency-Key` per logical call and `max_retries=0` in the SDK. An internal key for a reference upload cannot deduplicate a later HTTP request. When submission is uncertain, repeat the exact inputs, order and key. Reusing the key with different message content returns 409. Each reference slot has a stable upload key. An expired grant can be renewed once. A lost conditional PUT response can be retried and the Bridge verifies the object before accepting a message.

| Status | Action |
| --- | --- |
| 400 / 413 | Correct the format, unsupported option or size. Invalid input creates no message. |
| 409 | Check `idempotency_conflict` or `request_cancelled`. Chat has its own [cancellation framing](#chat-completions-sse-and-cancellation). |
| 502 | Inspect `image_upload_failed`, `image_download_failed`, `image_missing`, `image_count_mismatch` or `image_invalid`. An upload failure creates no message. For output errors, retrieve the original reply on the Bridge. |
| 504 / disconnect | Waiting stops locally. If the request ID is known, check `GET /api/messages/{request_id}` on the Bridge before retrying. The Images reply timeout includes result retrieval. |

### Chat Completions: SSE and cancellation

With `stream=False`, the regular REST response contains only the final answer.
With `stream=True`, the connector sends the assistant role first, followed by content chunks for each progress update and the final answer as they arrive.
Progress text ends with `\n\n` as a separator. After the final answer or cancellation, the connector sends `finish_reason: "stop"`, then `[DONE]`.
Each chunk carries text submitted through a tool call; it does not stream individual tokens as dots generates them.
While waiting, the connector sends SSE comments. It does not estimate usage because token counts and charges are unavailable.

Each content chunk also includes the custom `dots_bridge` attribute.
Use `kind` to distinguish progress from the final answer, and `message_id` and `sequence` to identify the received message.
On cancellation, the connector sends `dots_bridge.kind="cancel"` and `superseded_by`, then closes the stream without adding answer text.
A cancelled regular REST request returns HTTP 200 with an empty assistant answer and the same `dots_bridge` cancellation information.

```json
{
  "dots_bridge": {
    "kind": "progress",
    "request_id": "req_...",
    "message_id": "received-message-id",
    "sequence": 123
  }
}
```

### Responses WebSocket

Connect to `ws://127.0.0.1:8766/v1/responses` with a Bearer header only when a key is configured, then send:

```json
{"type":"response.create","model":"dots","input":"Hello"}
```

You can send `response.create` repeatedly on the same connection. A basic example using the official SDK:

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
    with client.responses.connect(max_retries=0) as connection:
        connection.response.create(model="dots", input="Please organize today's schedule")
        for event in connection:
            if event.type == "response.output_text.delta":
                print(event.delta, end="", flush=True)
            elif event.type == "response.completed":
                print()
                break
            elif event.type in {"error", "response.failed", "response.incomplete"}:
                raise RuntimeError(event.to_json())
```

After `response.created` and `response.in_progress`, the connector sends standard message/content/text events whenever progress or the final answer arrives.
Each request uses one response ID, with a separate output item for each piece of text.
Progress items have `phase="commentary"`; the final answer has `phase="final_answer"`.
A progress item's `response.output_item.done` completes that item, not the whole request.
After the final answer, the connector sends one `response.completed` event with all progress and final-answer items in `response.output`.
On failure, `response.failed` also preserves any progress already received in `response.output`.
Cancellation sends `response.completed` to end the wait, with `response.status="cancelled"` and `response.output=[]`.
The response's `metadata` identifies the cancelled request and its replacement through `dots_bridge_kind="cancel"`, `dots_bridge_request_id`, and `dots_bridge_superseded_by`.
This cancellation metadata is a dots-bridge extension.

The example above displays progress too. If you only need the final answer, select message items with
`item.phase == "final_answer"` from the completed response's `response.output` and use their content.
Receiving progress does not require `dots.subscribe`.
If you supply `stream_id`, the connector includes the same value in each event. Response events use FIFO order within a connection.
Later requests are forwarded to dots as soon as they arrive, allowing dots to decide whether they replace a request that is still awaiting an answer.
Separate WebSocket connections and HTTP requests can run concurrently.

<a id="push-messages-over-websocket"></a>

### Push messages over WebSocket

Push messages arrive as `dots.push` events, separate from the `response.*` events used for progress and final replies. You can receive them while waiting for a reply.
**Identify them by `type: "dots.push"` and `message.kind: "push"`; `message.request_id` is `null`.**
`message.id` identifies the received message itself and stays the same on redelivery.

After opening the WebSocket, subscribe with the following JSON. You can receive push messages without sending `response.create`.

```json
{"type":"dots.subscribe","consumer_id":"personal-agent"}
```

A successful subscription returns `dots.subscribed`, followed by push messages as they arrive.

```json
{
  "type": "dots.push",
  "consumer_id": "personal-agent",
  "message": {
    "id": "received-message-id",
    "sequence": 123,
    "kind": "push",
    "request_id": null,
    "channel": "default",
    "text": "I found new information about your earlier request.",
    "metadata": {},
    "received_at": "2026-10-22T03:00:00Z"
  }
}
```

Send an ACK after the required processing succeeds, such as adding the message to your personal agent's shared context.

```json
{"type":"dots.push.ack","message_id":"received-message-id"}
```

After saving the processing position in the bridge, the connector returns `dots.push.acked` and moves on to the next push message.
Only one push message is left unacknowledged at a time. If the ACK fails, the connector returns `error`; you can retry the ACK with the same `message_id`.
Resending the most recently successful ACK on the same connection is treated as confirmation that it was already processed.

| Event | Direction | Contents |
| --- | --- | --- |
| `dots.subscribe` | Client → connector | Subscribe to push messages with a `consumer_id` |
| `dots.subscribed` | Connector → client | Subscribed consumer, channel, and current cursor |
| `dots.push` | Connector → client | Push message; `message` uses the existing `ReceivedMessage` format |
| `dots.push.ack` | Client → connector | Specify the processed push message's `message_id` |
| `dots.push.acked` | Connector → client | Confirm the saved `message_id` and `sequence` |

The `dots.*` events are **dots-bridge extensions**. They are only sent to subscribed connections, so existing Responses clients continue to work.
For push messages, we recommend reading JSON from a raw WebSocket, as in the example below.
With the official SDK, read JSON through `recv_bytes()` and handle custom events yourself. Convert only standard events such as `response.*` to standard event types, and use a single receive loop per socket.

```sh
python examples/websocket_push.py --consumer-id personal-agent
# Receive replies and push messages on the same socket
python examples/websocket_push.py --consumer-id personal-agent --message "Hello"
```

The example acknowledges messages after displaying them and keeps the connection open. In an application, acknowledge only after the message has been durably incorporated.
After a disconnect, reconnect and subscribe with the same `consumer_id` to receive unacknowledged messages again. A message may be redelivered if processing succeeded but the connection closed before the ACK arrived. Use `message.id` to deduplicate external side effects.

Keep `consumer_id` fixed for the receiving personal agent, rather than creating one per conversation channel such as LINE or phone.
A different ID receives stored push messages independently from the beginning. IDs must be 1–118 characters using letters, digits, or `_ . : -`; the bridge's internal consumer name is `openai-ws:<consumer_id>`.
The channel is fixed by the connector's `--channel` startup option. Do not change the channel for an existing consumer.
Within one connector process, concurrent subscriptions for the same consumer are rejected with 409. Do not use the same consumer concurrently across separate connector processes either.
This push-only consumer skips and acknowledges request-bound `progress`, `reply`, and `cancel` messages.
It does not affect other consumers' processing positions.

## Host MCP

Connect to `/host/mcp` using MCP Streamable HTTP. Set `host_mcp_token_sha256 = ""` for private keyless access. Omission disables the endpoint. A nonempty SHA-256 digest instead requires `Authorization: Bearer <host-token>`. The Dot subscribes and writes replies through its OAuth-authenticated `/mcp` endpoint. [Novia private deployment](../DEPLOYMENT.md#应用私有入口)

| Tool | Arguments and result |
| --- | --- |
| `send_message` | `message` accepts the same fields as `POST /api/messages` and requires a nonblank `idempotency_key`. Returns the persisted request with its `request_id`. Reuse the key and the original payload when retrying. |
| `get_message` | `request_id` returns the request, delivery status and any final reply. |
| `list_subscriptions` | Returns active subscriptions with their channels and IDs. |
| `list_inbox` | `consumer_id`, optional `channel` and `limit` (1–100, default 20). Returns the saved `cursor` and unread `messages` in increasing sequence order. |
| `acknowledge_received` | `consumer_id`, `sequence` and the same `channel` advance the saved cursor through the last processed receipt. Returns the resulting `cursor`. |
| `list_history` | Optional `query` contains `channel`, `request_id`, `since` (inclusive), `until` (exclusive), `before` and `limit` (1–100, default 20). Use ISO 8601 timestamps with a timezone. Returns `entries` and `next_cursor`. |
| `request_artifact_upload` | `artifact` contains the filename, byte length, Base64 MD5 digest, idempotency key and optional content type. Use the grant to upload directly to R2. |
| `get_artifact_download` | `artifact_id` returns a short-lived direct download URL and file metadata. |
| `list_artifact_metadata` | Pass up to 25 `artifact_ids` for published attachment names, sizes and content types. Reads Bridge metadata without contacting R2. |
| `preview_management` | `operation_id` is a UUID. `selection` accepts explicit `targets` or an ISO 8601 `before` cutoff with timezone. Saves the confirmed scope and returns counts. |
| `apply_management` | Applies the preview with the same `operation_id`. Returns removed and skipped counts and `pending_files`. Repeat the ID to finish pending R2 deletions. |

Read and process the inbox in order, then ACK the last successfully processed receipt. Repeating a read before ACK returns the same unprocessed receipt IDs. Assign one stable consumer ID per logical consumer and use the same channel filter on each call. A new consumer starts at 0. Deduplicate external effects by receipt ID. On reconnect the VPS can supply receipts recorded while the host was offline. Drafts created without network access need client-side storage until submission.

History covers the Bridge's outbound requests and incoming progress, replies, pushes and cancellations. Each entry contains `id`, `kind`, `request_id`, `channel`, `text`, `metadata`, `artifact_ids` and `timestamp`. Receipt entries include `sequence`, and replacement cancellations include `superseded_by`. To get the next page, set `before` to the returned `next_cursor` and reuse the filters. History reads and inbox ACKs use independent cursors. Manual pruning removes eligible requests and retains their receipts. The Dot maintains its own ChatGPT conversation. [Storage behavior](#storage-delivery-and-operations)

Explicit management targets use `kind` and `id`. `request` includes the request's receipts. `receipt` targets one receipt. `terminal_receipt` takes a request ID and `event` of `reply` or `cancel`. `reply_artifact` takes a request ID, and `receipt_artifact` takes a receipt ID. Both accept `artifact_id` and remove that message's reference. In-flight requests are skipped. R2 originals can be removed once their last reference and active upload grant are gone. Removed receipts retain the sequence needed for an ACK already in flight.

<a id="http-api"></a>

## 🌐 HTTP API

Native endpoints use JSON request bodies. When `api_key` is empty or absent, the private API ignores Authorization and Origin. A nonempty value requires `Authorization: Bearer <api_key>`. Keyless API and host MCP routes reject requests arriving with the configured public HTTPS hostname or Cloudflare tunnel headers. Keep these routes off all public proxies. Host MCP is configured separately. [Host MCP](#host-mcp)

| Method and path | Description |
| --- | --- |
| `GET /health` | Process health check; no authentication required |
| `GET /api/subscriptions` | Active subscription IDs, channels, and expiration times; excludes callbacks and secrets |
| `POST /api/messages` | Save a request and return 202 |
| `GET /api/messages/{request_id}` | Get delivery status and the stored final reply |
| `GET /api/messages/{request_id}/responses?after=0&limit=100` | Get the request's progress, final reply, and cancellation in stored order |
| `POST /api/artifacts/uploads` | Reserve a file and get a short-lived R2 upload grant |
| `GET /api/artifacts/{artifact_id}/download` | Get a short-lived R2 download grant and file metadata |
| `DELETE /api/subscriptions/{subscription_id}` | Unsubscribe and cancel undelivered requests |
| `GET /api/received?after=0&limit=100&channel=default` | List received progress, final replies, cancellations, and push messages (`channel` is optional) |
| `GET /api/consumers/{consumer_id}?channel=default` | Get or initialize a consumer's processing position |
| `POST /api/consumers/{consumer_id}/ack` | Advance the processing position with `{"sequence": 123, "channel": "default"}` |

Received-message and per-request response lists return `{"messages": [...]}`; consumer operations return `{"cursor": 123}`.
`after` selects messages after the given sequence; `limit` accepts 1–100.
Per-request response lists return `progress`, `reply`, and `cancel`, or 404 if the request does not exist.
Normally, the client's background receiver lists and acknowledges messages.
For manual handling, synchronous and asynchronous clients provide `list_received()`, `get_consumer_cursor()`, and `acknowledge_received()`.
Listing received messages alone does not advance the processing position.
Both clients also provide `list_response_messages()` for per-request responses. The asynchronous client provides `iter_responses()` to receive responses as they arrive until completion.

Send JSON in the following format. All fields except `text` are optional.

```json
{
  "text": "Hello",
  "channel": "default",
  "subscription_id": "sub_...",
  "metadata": {"source": "my-app"},
  "idempotency_key": "my-request-001"
}
```

The response includes fields such as `request_id`, `event_id`, `delivery_status`, `reply_status`, and `reply`.

| Field | Values and meaning |
| --- | --- |
| `delivery_status` | `queued` / `delivering` / `accepted` / `failed` / `cancelled` |
| `reply_status` | `pending` / `replied` / `expired` / `cancelled` / `not_requested` (inbox mode only) |
| `reply` | Stored final reply, or `null` while awaiting a reply |
| `superseded_by` / `cancelled_at` | Replacement request ID and cancellation time; returned only for cancellation by supersession |
| `attempts` | Number of Webhook delivery attempts |
| `status_code` | Last Webhook HTTP status received |
| `error` | Error code without sensitive information; `null` on success |

**202 means the request was saved; `accepted` means the dots Webhook accepted the HTTP delivery.**
A completed answer is indicated by a reply saved through `respond_sync(request_id, text)`, which sets `reply_status` to `replied`.
Calling `respond_sync(..., action="progress")` leaves `reply_status` as `pending`.

### Single inbox

For [PI-6](pi-6-messages.md), send `reply_mode: "inbox"` on `POST /api/messages` using
the configured `inbox_channel` (default `default`). The request tracks webhook delivery
only. The response has `reply_status: "not_requested"`. Dot calls `reply(text?, attachments?)`
once per independent message. The ordered attachments are uploaded artifact handles.
Each call appends a push to that channel with a null request ID. A repeated transport
idempotency key identifies a retry. With no stable key each invocation is distinct.
Read and acknowledge messages through the existing channel inbox.

An inbox event carries `reply_mode: "inbox"`, text, channel, metadata and optional
`artifact_ids`. Only the sender gets a request ID for tracking delivery. Synchronous
events include a request ID for `respond_sync`. Metadata never controls routing.

### Attachments and final sends

Use `respond_sync(request_id, text, attachments)` to complete a synchronous request.
Its receipt inherits the request channel and metadata. Use `reply(text, attachments)`
for each independent message. It returns `{"sent": true}`. The receiving application
gets a push with `request_id: null`. Send text, ordered attachment IDs, or both.
A file-only receipt has `text: ""`.

1. To upload from the application, call `request_artifact_upload` on either Python
   client or POST to `/api/artifacts/uploads`. Dot uses the MCP tool of the same name.
   Pass a basename, `size_bytes`, `content_md5` (Base64 of the 16 raw MD5 digest bytes),
   `idempotency_key`, and optional `content_type` (defaults to `application/octet-stream`).
2. For a `pending` grant, PUT the original bytes to `upload_url` with all
   `required_headers` using a separate HTTP request. Keep the Bridge token on Bridge calls.
   The grant also contains `artifact_id` and `expires_at`. Retry an expired grant
   using the original parameters. After a lost upload response, a subsequent PUT
   can return `412`. Use the existing ID and let Bridge verify the object on send.
   A `ready` grant contains the ID and status for an already published attachment.
3. Send the ID in `artifact_ids` using `send_message` (or `POST /api/messages`) from
   the application. Dot passes IDs in `attachments` to `reply` or `respond_sync`. Application requests with attachments
   also require a message idempotency key. The event and request status expose
   `artifact_ids` for the original request. Request status adds `reply_artifact_ids`
   for the final reply. Receipts expose their own attachment IDs as `artifact_ids`.
4. Call `get_artifact_download` through a Python client or MCP, or use the application
   GET route. The grant has `download_url`, `expires_at`, `filename`, `content_type`,
   and `size_bytes`. Download via R2 and request a new grant when the link expires.
   A deleted object returns `404` on the next grant request.

The limit is 20 MiB per file and four files per message. Grants last ten minutes.
Files use a private bucket with download disposition. The filename and declared
media type are metadata for the caller. Bridge verifies storage and size while
R2 checks the signed upload digest. Manage retained objects in R2.
For files associated with a text-only OpenAI-compatible response, use its Bridge
request ID to fetch the receipts from the native API. `dots.push` includes any
attachment IDs in its existing receipt object.

### Response idempotency and cancellation rules

The transport supplies the progress retry key when available. Each unkeyed tool call creates a separate update.
Retrying the same request, key, and text returns the same received message; changing the text returns 409.
New progress is rejected after a final answer, but retrying an already stored progress update with identical text succeeds.

`respond_sync(..., action="cancel", superseded_by=...)` must target an older, unfinished request. Its replacement must be a real, newer request on the same channel and subscription.
Retrying the same pair returns the same notification; changing the replacement is rejected.
After cancellation, the older request cannot receive new progress or a final answer.
The MCP instructions and tool descriptions also specify that normal completion or a conclusion that no action is needed must send a final reply with `respond_sync`, and independent requests must not be cancelled.

<a id="asgi-integration"></a>

## 🧩 ASGI integration

FastAPI is not a required dependency. You can run or embed the bridge as a Starlette ASGI app.

```python
from dots_bridge import Settings, create_app

app = create_app(Settings.from_file("bridge.toml"))
```

```sh
uvicorn main:app --host 127.0.0.1 --port 8765 --workers 1 --no-access-log
```

The delivery worker starts and stops with the app's lifespan.
If you mount the bridge inside another ASGI app, invoke its lifespan too.
The OAuth well-known and operational endpoints must be accessible from the public origin's root.
We recommend starting with a standalone server.

To receive messages within the server process, you can also register `@bridge.on_received` on `DotsBridge`.
With `create_app(settings, bridge=bridge)`, receiving starts and stops with the app's lifespan; the default consumer is `in-process`.
See [examples/embedded.py](../examples/embedded.py) for an implementation.

<a id="storage-delivery-and-operations"></a>

## 💾 Storage, delivery, and operations

- **Designed for a single owner.** The bridge does not provide multitenancy or identity management for a public service.
- Configuration uses TOML. SQLite stores subscriptions, requests, delivery status, progress, final replies, push messages, consumer positions, and OAuth state.
  OAuth access tokens last one hour; refresh tokens last 30 days. Connections survive server restarts.
- Version 0.9.0 starts with schema 8. Earlier stores require an explicit reset. Startup never migrates or erases them.
  Stored received-message IDs, sequences, and consumer positions are preserved. The connector does not access the database directly.
- Webhook callback URLs and secrets are encrypted with Fernet. The whole database, including message text, replies, and metadata, is not encrypted.
  Store the database, configuration, and backups where only the owner can read them.
- Callbacks are verified with a signed challenge, and deliveries are signed using Standard Webhooks.
  Only HTTPS and public IP addresses are allowed, and connections are pinned to a DNS-validated IP. Redirects and environment proxies are not used.
- Network failures and HTTP 408, 425, 429, and 5xx responses are retried a limited number of times. Permanent errors such as 410 and 413 are not retried.
  A 410 response removes the subscription. Retries keep the same event ID and body, with a new signature for each attempt.
- Undelivered requests resume on startup. If the server stops during delivery, the request resumes after the 30-second lease expires.
  Delivery can be duplicated if the connection closes after acceptance. Make side effects on the dots side idempotent too.
- Each request has one final reply. Repeating the same reply text succeeds; replying again with different text is rejected.
  Multiple progress updates can be saved through `respond_sync(..., action="progress")` and delivered in order through SSE, WebSocket, or the application's receiver.
  Streaming individual dots generation tokens and automatically retrieving conversation logs are unsupported.
- Requests are sent to an active subscription. Sending without a subscription returns 409.
  Unsubscribing, expiration, or explicit OAuth revocation stops undelivered requests. HTTP requests already in progress cannot be recalled.
- MCP cursor replay of event history is unsupported; the bridge returns `cursor: null`.
  Internal outbox retries and MCP history replay are separate features. Even `ttlMs: null` produces a finite subscription expiration time.
- The package stores the text passed to `respond_sync(..., action="progress")` and `reply`.
  It cannot guarantee that dots calls these tools or processes a request immediately.
  State the expected reply or notification method in your request to dots.
- `prune` does not delete received messages or consumer positions. Unprocessed progress and final replies remain available from the received-message list even after their requests are deleted.
  Monitor database size during long-running deployments.

### Retention and recovery

Dots manages conversation context. Bridge persists a separate operational copy of accepted input and output for delivery, recovery and replay of receipts. No automatic history deletion or backup rotation is enabled by the package. The owner controls retention. The CLI's 30-day cutoff is a **preview default**, with no deletion until the operator applies a saved plan.

| Data | Exposure and protection | Retention and recovery |
| --- | --- | --- |
| SQLite, WAL and local snapshots | The service and authorized operators can read text, event JSON, metadata, replies, receipts, attachment records and consumer positions. Fernet covers webhook destinations and secrets. Message data has no application-level encryption. | Retained until maintenance. Protect database sidecars like the main file. Use consistent backups with the original `storage_key`. A logical delete cannot erase old backups or guarantee removal from free pages. |
| Private R2 objects | The operator, storage credentials and holders of valid grants can access original bytes within their permissions. Bridge does not encrypt objects before upload. Verify storage controls independently. | Expiring a grant does not delete the object. Only eligible, unreferenced objects can be removed. Restore deleted files from an independent object backup. |
| Backups and logs | Restrict to operators, encrypt backup storage and verify rotation separately. Connector lifecycle logs contain identifiers, timings and error codes. Proxy logging is deployment-specific. | Bridge cleanup covers neither backups nor logs. The recovery window ends with the last usable matching backup. See the [deployment policy](../DEPLOYMENT.md#清理云端记录). |

Use `dots-bridge cleanup --days 30` to save a preview. Check active work, pending delivery, shared files and upload grants before applying its `operation_id`. A cutoff preview includes `pushes` and `unconfirmed_pushes`. The latter counts pushes with no matching registered consumer or at least one matching channel-specific or global cursor below the push sequence. A cursor can be stale or deliberately advanced. It cannot establish that a human read anything. **These counts do not exclude pushes from deletion.** Check other unprocessed receipts separately. Missing counts on a legacy plan mean unknown. Use a new preview to refresh scope and counts.

The apply step rechecks active work, references and upload grants. It preserves cursors, deduplication keys, fingerprints and minimal removal records. Repeat the same ID for `pending_files`. `prune` removes expired request rows without the cleanup tombstones and may allow reuse of an old request key. Neither ACK nor a reply timeout removes history.

The 30-second lease for interrupted deliveries does not make normal new requests wait 30 seconds.
dots processes requests asynchronously after Webhook acceptance. See [OpenAI's delivery specification](https://developers.openai.com/plugins/build/mcp-events#handle-delivery-responses).

Stopping the receiver while a synchronous handler is running does not interrupt that function.
The synchronous client's reply wait is also subject to HTTPX timeouts for individual network operations.
Use the asynchronous client if you need a strict wait deadline that includes time spent in network operations.

<a id="implementation-and-references"></a>

## 📚 Implementation and references

FastMCP 4.1 or later and the MCP Python SDK handle MCP 2.0 (`2026-07-28`),
HTTP transport, tool schemas and calls, and standard OAuth endpoints.
The bridge adds the three draft Events methods through FastMCP's `ServerExtension`.
Small middleware components in `mcp.py` handle the current SDK dropping `capabilities.events`
and compatibility with OpenAI's tool authentication metadata.

- [OpenAI MCP Events](https://developers.openai.com/plugins/build/mcp-events)
- [OpenAI Authentication](https://developers.openai.com/plugins/build/auth)
- [FastMCP MCP 2.0 support](https://github.com/PrefectHQ/fastmcp/blob/main/dev-docs/v4-notes/protocol-2026.md)
- [FastMCP Extensions](https://github.com/PrefectHQ/fastmcp/blob/main/fastmcp_slim/fastmcp/server/extensions.py)
- [MCP SDK Events capability issue](https://github.com/modelcontextprotocol/python-sdk/issues/3640)

### 原生文字兼容性

私网 /api 的 JSON 请求接受大小写不同的 application/json 和 charset 参数。正文按原文保存，判空时将 U+FEFF 和 Unicode 空白视为空白。纯空白输入返回 422；带实际文字的换行、前后空格和 BOM 均原样保留。纯附件消息仍使用空字符串。客户端读取历史时需要兼容旧版本已接收的不可见字符，避免阻塞后续消息。
