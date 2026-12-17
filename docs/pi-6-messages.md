# PI-6 · Dot 单收件箱

**0.8.0 的原生异步协议。** 按 2026-12-17 确认的收件规则，所有 Dot 异步消息都进入 `/dots bind` 指定的唯一单聊。Pi 侧见 pi-dots 仓库的 `docs/pi-6.md`。当前部署记录见[运维文档](../DEPLOYMENT.md)。

## Dot 工具

每次 `reply` 发送一条。可在用户插话前后连续发送，也可以由后台任务稍后直接发图。

```text
reply(text="第一套做好了。")
reply(text="第二套", attachments=[已上传的图片引用])
reply(attachments=[第三张图片引用])
```

正文、附件至少提供一项。附件沿用 `request_artifact_upload`、原件 PUT、上传回执中的有序 `artifact_id`，最多四个。MCP 上传工具可以省略幂等键，续签同一预留时沿用显式键。`reply` 无需提供请求、会话、频道、进度、终答或重试参数，成功返回 `{"sent": true}`。实际收件频道由 Bridge 的 `inbox_channel` 指定，默认 `default`。无需存在进行中的请求或有效事件订阅即可向该收件箱发信。

## 两个独立方向

1. **Pi 发往 Dot。** 通过 `POST /api/messages` 传 `reply_mode: "inbox"`，使用对应频道的订阅。Bridge 保存原文及附件，在事件 metadata 只添加模式标记 `pi_dots/inbox=true`。发信方式由 MCP 工具说明提供。`request_id` 只用于跟踪入队、Webhook 投递和故障排查。入队返回 `reply_status: "not_requested"`、`reply: null`，读投递状态不消费收件。Pi 发送重试复用原幂等键。应用侧 metadata 中的 `pi_dots/inbox` 是此协议的保留字段。
2. **Dot 发往 Pi。** [工具](../src/dots_bridge/mcp.py)调用 [Bridge](../src/dots_bridge/bridge.py) 现有独立推送写入路径。无论用户从哪个单聊发起，来信均为 `kind=push`、`request_id=null`。不查原文、不按最近请求推断、不等结单，也不受旧请求等待期限影响。每条消息在 `received_messages` 中有自己的 `id`、`sequence`、正文及附件。绑定、显示和读入后续模型历史由 pi-dots 负责。
3. **恢复。** 复用频道收件箱 `GET /api/received` 和按消费者保存的 ACK。ACK 仅表示已在本机持久接收。重拉按回执 ID 核销，同文新消息独立保留。仍使用现有附件引用计数、清理记录与日志轮转。schema 7 无需迁移。

工具优先用调用方提供的 HTTP `Idempotency-Key` 或调用级 metadata 作发送键，重放同键同内容只写一次，修改载荷返回冲突。缺少可复用调用键时，每次调用单独生成 UUID。无键重发与有意重复发送无法区分，不能用正文或可重复使用的 JSON-RPC 序号去重。

## 同步边界与验收

Dot 侧 MCP 的 `get_message` 将此类事件标为 `reply_mode=inbox` 和 `reply_status=pending`，兼容先核对事件是否仍可回复的监听器。每次发信后仍可继续发。应用侧原生 HTTP 和 Host MCP 保留 `not_requested`，表示应用无需等终答。两边共用一条事件记录，不为来信建立请求关联。

同步 Pi、OpenAI REST/SSE、Responses WebSocket、Images 仍使用单终答协议。普通客户端省略 `reply_mode`，`send_to_app(kind="reply", request_id=...)` 完成原请求。请求型 `progress/reply/cancel` 不额外生成收件箱气泡。旧工具目录可使用 `send_to_app(kind="push", text=...)` 向默认收件箱发送。旧终答工具若明确引用已标记的收件箱请求，适配层会将该次发送转为独立消息。

自动化复现用 `.venv/bin/python -m pytest -q tests/test_inbox.py`，覆盖无请求发送、同文两次、图文和纯图、稳定键重放与冲突、并发同步请求隔离。夹具使用临时 SQLite、HTTP/MCP、模拟回调和对象存储。其他回归见 [Development](../README.md#development)。
