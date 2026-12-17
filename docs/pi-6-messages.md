# PI-6 · Dot 单收件箱

**0.9.0 的原生异步协议。** 按 2026-12-17 确认的收件规则，所有 Dot 异步消息都进入 `/dots bind` 指定的唯一单聊。Pi 侧见 pi-dots 仓库的 `docs/pi-6.md`。当前部署记录见[运维文档](../DEPLOYMENT.md)。

## Dot 工具

每次 `reply` 发送一条。可在用户插话前后连续发送，也可以由后台任务稍后直接发图。

```text
reply(text="第一套做好了。")
reply(text="第二套", attachments=[已上传的图片引用])
reply(attachments=[第三张图片引用])
```

正文、附件至少提供一项。附件沿用 `request_artifact_upload`、原件 PUT、上传回执中的有序 `artifact_id`，最多四个。MCP 上传工具可以省略幂等键，续签同一预留时沿用显式键。`reply` 无需提供请求、会话、频道、进度、终答或重试参数，成功返回 `{"sent": true}`。实际收件频道由 Bridge 的 `inbox_channel` 指定，默认 `default`。无需存在进行中的请求或有效事件订阅即可向该收件箱发信。

## 两个独立方向

1. **Pi 发往 Dot。** `POST /api/messages` 传 `reply_mode: "inbox"` 和收件频道。Bridge 只向发送端返回请求 ID、`reply_status=not_requested` 和投递状态。事件 data 带 `reply_mode=inbox`、原文、频道、元数据和可选附件列表，省去请求 ID。
2. **Dot 发往 Pi。** `reply` 向配置的 `inbox_channel` 追加一条 `kind=push`、`request_id=null` 的消息，返回 `{"sent": true}`。有传输幂等键时按键重试，无键时每次独立发送。正文相同也保留两条，附件按传入顺序展示。
3. **恢复。** `GET /api/received` 与 ACK 使用独立消费者。Pi 先落整页再 ACK，按回执 ID 去重，空闲后逐条展示。
4. **同步。** Pi 同步和 OpenAI REST、SSE、Responses WebSocket、Images 继续使用有请求 ID 的事件，调用 `respond_sync(request_id, text, attachments)` 交付终答。可选 `action="progress"` 提交进度，`action="cancel"` 配合 `superseded_by` 处理明确替代的请求。
5. **切换。** schema 8 直接建空业务表，不迁移旧收发数据。保留订阅和连接配置，刷新 Dot 工具目录，删除旧工具调用约定。详情见[运维文档](../DEPLOYMENT.md)。
