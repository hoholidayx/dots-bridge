# Dots 回图与 Orca 主动消息

**图片 API 已实现并通过[联调验收](dots-image-and-orca-pi-plan.md#api-acceptance)。Orca 回图和推送仍为设计提案。** 本文对应[两项独立计划](dots-image-and-orca-pi-plan.md)。通用客户端看第二节，开发 [Pi 插件](orca-pi-integration.md)可从[第三节](#pi-display)直接开始。插件只使用现有 Orca、Pi 与 Bridge 原生能力，无需安装或启动 OpenAI Connector。

| 用户操作 | 入口 | 用户看到的结果 |
| --- | --- | --- |
| 在通用聊天客户端发图提问 | Chat Completions，模型 `dots` | 文字回答，保留原生请求 ID 供查询附件 |
| 在绘图客户端明确要求生成或编辑图片 | Images API，模型别名 `dots-image` | 只取本次最终回复的一张图片，返回 `data[0].b64_json` |
| 在 Orca 单聊问问题，Dot 顺带回图或只回图 | Pi provider 读取原请求的最终回执 | 在同一条回答里保留说明文字并嵌入本机绝对路径的 Markdown 图片 |
| 在 Novia 单聊交办独立任务 | [PI-5 异步派单](orca-pi-integration.md#async-delegation)按原请求查询 | 原会话收到任务编号和终态，按需读取结果与附件。任务回执不进主动推送收件箱 |
| Dot 主动推送日报、提醒或图片 | Pi 插件的独立收件箱 | 指定单聊的独立“Dots 推送”通知，不发起模型调用 |

## 一、接口选择

| 选项 | 协议与代价 | 决定 |
| --- | --- | --- |
| OpenAI Images API | [生成](https://developers.openai.com/api/reference/resources/images/methods/generate)和[编辑](https://developers.openai.com/api/reference/resources/images/methods/edit)分别有标准路径，SDK 可直接取图片。调用者明确声明只需要图片 | 已采用。同一 Connector 下的独立路由和结果转换，复用 Bridge |
| Chat Completions 的图片生成选项 | [官方 Chat 参数](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)中 `image_url` 是输入，输出 `modalities` 列出 text 和 audio。没有标准的图片输出开关。官方内置 `image_generation` 工具属于 [Responses API](https://developers.openai.com/api/docs/guides/image-generation) | 不做 Responses，不发明 `modalities:["image"]`、Markdown 签名链接或自定义 Base64 文本协议 |
| Chat function tools 或单独 MCP 工具 | 客户端需支持工具注册、调度、结果回传。函数调用本身不产出图片。当前 Connector 拒绝客户端工具 | 首版不增加。以后有 Agent 需要时只做调用 Images 的薄适配 |
| Orca 原生回图和推送 | Bridge 已能把文字、图片或两者放进同一条回执。Pi 可以消费并显示 | 直接读原生回执，避免丢掉说明、重复生图或把推送错配给正在等待的请求 |

[ComfyImageBridge 的现有接口](../../ComfyImageBridge/docs/openai-images.md)已负责 ComfyUI 工作流、模型参数和队列，也已提供 Images 和 MCP。两个项目可以共享调用格式，客户端显式选择 base URL 和模型。Dots 仅把任务交给指定 Dot，不代理 ComfyUI 的调度，也不自动切到另一后端。使用 Dots 自己的 Bearer 鉴权和超时配置。

## 二、OpenAI 兼容接口 · Images 只返回图片

### 2.1 首版契约

在现有 Connector 上分别用 `--image-generations` 和 `--image-edits` 开启，均默认关闭。两条路由都沿用 Connector 的鉴权、Origin 检查、HTTP 幂等键、错误结构及 `X-Dots-Request-ID`。功能关闭时不公布图片模型，显式向 Chat 发送该保留别名时提示使用 Images，防止被原有任意模型别名逻辑误当聊天。别名只选择适配方式，无法固定 Dot 内部的生图模型。

| 路由 | 请求 | 输出 |
| --- | --- | --- |
| `POST /v1/images/generations` | JSON，非空 `prompt`，`model="dots-image"` | 同步等待一次最终回复 |
| `POST /v1/images/edits` | multipart，非空 `prompt`，`image` 或重复的 `image[]`，1–4 张有序参考图，拒绝混用两种字段 | 同样只返回一张结果图，不能把输入参考图当成输出 |

- 默认且仅支持 `n=1`、`stream=false`、`size=auto`、`quality=auto`、`output_format=png`、`response_format=b64_json`。可省略这些字段和 `model`，模型默认是 `dots-image`。显式要求固定尺寸、蒙版、透明背景、URL、部分图或其他未支持选项时，在投递前返回 400，标明参数。后续按实际能力逐项扩展。
- 首版只接受 PNG 结果。明确要求 Dot 上传单张 PNG，校验真实格式后原样返回。JPEG/WebP 如需兼容，另行验收有界解码转 PNG，不能直接冒充 PNG。编辑输入沿用[Chat 图片校验与预算](dots-image-and-orca-pi-plan.md)，对 multipart 的文件数、单字段和总读入量另作限制。
- 配置目标 Dot 的[工作说明](../.agents/skills/dots-bridge/SKILL.md)，明确识别 `metadata.protocol` 为 `images.generations` 或 `images.edits` 的请求。让 Dot 用可用能力生成或编辑，成功后上传结果并用同一 `request_id` 最终回复。不得把任务结果作为 push。若事件没有 metadata，通过 `get_message` 读取。不能生成时如实说明，禁止凭空补图。部署前先验证目标 Dot 能实际生成、取得字节并上传。
- 保持原始 prompt 和已验证的附件顺序，按 Bridge 的 16,000 码点限制校验。不额外添加任务前缀。普通 Chat 请求不注入生图指令。

下面是 SDK 生成示例。多图编辑用法见[完整示例](../examples/openai_images.py)。

```python
import base64
import os
from pathlib import Path
from uuid import uuid4
from openai import OpenAI

key = str(uuid4())  # 仅在创建新任务时生成，重试复用原值
with OpenAI(
    base_url="http://127.0.0.1:8766/v1",
    api_key=os.environ["DOTS_BRIDGE_API_KEY"],
    timeout=660,
    max_retries=0,
) as client:
    result = client.images.generate(
        model="dots-image",
        prompt="画一幅雨夜街景水彩画",
        n=1,
        extra_headers={"Idempotency-Key": key},
    )
    Path("result.png").write_bytes(base64.b64decode(result.data[0].b64_json, validate=True))
```

### 2.2 一次请求怎样变成一张图片

1. 编辑请求按槽位上传参考图。调用 [AsyncBridgeClient.send_message](../src/dots_bridge/client.py)，固定 channel、subscription、协议、模型、正文和有序输入 ID。对带图请求生成必需的消息键。跨 HTTP 重试要求复用原 `Idempotency-Key`，同键改内容返回 409。收到 202 仅表示入队。
2. 使用 `wait_for_reply` 取得完整状态，保留 `reply_artifact_ids`。校验返回的 `request_id` 与原请求一致。不取请求的输入 ID、progress、push、历史最新附件或正文里的链接。
3. 按[原生附件协议](reference.md#attachments-and-final-sends)逐项申请下载授权。先按数量和元数据限制预算，再用独立客户端读取受信对象存储的短期授权地址，禁止转发 Bearer、跳转或记录 URL。流式累计实际字节并核验长度、文件签名、尺寸、像素和可解码性。每张及整次下载分别上限 20 MiB 和 80 MiB，逐件处理并限制并发。授权过期重取同一 ID，受总等待期限约束。
4. 生成和编辑共用一套筛选规则。只看原请求最终回执中的附件。即使正文有说明、追问或 Markdown 图片链接，只要附件中恰好有一张合规 PNG，其他附件均可确认为非图片，就只返回这张 PNG。按媒体类型识别附件，忽略大小写和 `charset` 等参数，校验后跳过 UTF-8 文本、JSON 和可识别的 PDF。无法判断的附件、损坏图片、复用输入 ID 或多张图片均明确报错。原始回复和全部附件保留在 Bridge。正文中的链接和 Base64 不作为图片附件。
5. 返回 `{"created": <完成时的 Unix 秒>, "data": [{"b64_json": "<原始 PNG 的 Base64>"}]}`。不加 data URL 前缀、说明、推送内容、签名 URL 或虚构的用量。客户端依据响应头关联原请求。

| 情况 | 处理约定 |
| --- | --- |
| 没有图片附件 | 502 `image_missing`。`error.message` 区分只回复文字、只有非图片附件和空回复，说明需要一张 PNG，给出 Bridge 原文查询路径。保留 `error.request_id` 和 `X-Dots-Request-ID`，不在错误中回显正文或链接 |
| 多张结果图 | 502 `image_count_mismatch`，不擅自挑选其中一张 |
| 下载失败、失效、格式错误 | 区分 `image_download_failed`、`image_invalid`。保留请求 ID，允许按原 ID 重新取附件，不再次生成 |
| 取消、超时、断线 | 取消返回 409，等待超时返回 504，已知请求 ID 时附带该 ID。沿用 `x-should-retry: false`，断线只停止本地等待。恢复先查询原请求 |
| 普通 Chat 意外收到纯图 | 继续使用文本协议，给出附件数量与原生查询提示。图文回复保留文本，客户端凭请求 ID 获取原图。不能由 Chat 自动再调用 Images |

<a id="pi-display"></a>

## 三、独立 Pi 插件 · Orca 显示回复和推送

### 3.1 已核对的 Pi 与 Orca 行为

以下依据本机 Pi `046b6e9d5` 和 Orca `c32280911` 的源码及已有测试用例，尚未做设备联调。

- Pi 的 [AssistantMessage](../../../../pi/pi/packages/ai/src/types.ts) 内容类型包含文字、思考和工具调用，不含图像。扩展的 [sendMessage](../../../../pi/pi/packages/coding-agent/docs/extensions.md) 可发送带文字与图片块的自定义消息。[实现](../../../../pi/pi/packages/coding-agent/src/core/agent-session.ts)在空闲时追加消息，忙时显式设置 `triggerTurn:false` 可延后追加。避免 `sendUserMessage`、`triggerTurn:true` 和需要等待下一轮的 `nextTurn`。
- Orca [RPC 映射](../../../../orca/orca/src/main/pi/rpc/rpc-messages.ts)将 `display:true` 的 custom 消息在 `message_end` 转为独立的 system 行。[空闲分支](../../../../orca/orca/src/main/pi/rpc/rpc-turns.ts)和[已有测试](../../../../orca/orca/src/main/pi/rpc/rpc-extension-message.test.ts)覆盖无活动轮的消息处理。[解码器](../../../../orca/orca/src/main/native-chat/transcript-decoding/transcript-line-decoders-omp.ts)可把 Pi 的 `image` 块转成 `image-ref`。Pi TUI 自定义 renderer 不会直接在 Orca 执行。
- [桌面消息行](../../../../orca/orca/src/renderer/src/components/native-chat/messages/rows/NativeChatAssistantMessageRow.tsx)有图片附件渲染路径。[手机消息行](../../../../orca/orca/mobile/src/session/native-chat/transcript/messages/MobileNativeChatMessage.tsx)对 system 跳过普通正文渲染，[通知组件](../../../../orca/orca/mobile/src/session/native-chat/transcript/notices/MobileNativeChatNoticeRow.tsx)的普通分支只提取文字。因此每条自定义消息必须有可独立理解的文字。手机仅传图片块可能看不到内容。
- [Pi 的模型消息转换](../../../../pi/pi/packages/coding-agent/src/core/messages.ts)会把 custom 消息转换为 user。关闭触发只阻止即时调用，不等于排除后续上下文。[扩展 API](../../../../pi/pi/packages/coding-agent/src/core/extensions/types.ts)里的 `pi.sendMessage` 返回 void，[会话持久化](../../../../pi/pi/packages/coding-agent/src/core/session-manager.ts)还可能延至首次真实对话。均不能把函数返回当成已显示或落盘的凭据。

### 3.2 普通回复首选 Markdown 绝对路径

用户已验证 Markdown 图片使用本机绝对路径可以在会话中直接渲染。建议将它作为 Orca 普通回复的默认方案。Pi 仍返回一条 assistant 文本消息，图片由 Orca 渲染，不需要额外的 assistant 回合、图片工具或第二条自定义消息。以下是本机生成的消息正文示例，实际发送时不带代码围栏。

```markdown
这是两版配色对比。

![Dots 图 1 · K7M2](/Users/example/DotsMedia/a82f/7be3/01.png)

![Dots 图 2 · K7M2](/Users/example/DotsMedia/a82f/7be3/02.png)
```

[桌面 Markdown 图片组件](../../../../orca/orca/src/renderer/src/components/native-chat/media/images/NativeChatMarkdownImage.tsx)能解析本地文件目标。手机的[正文组件](../../../../orca/orca/mobile/src/session/native-chat/transcript/message-content/MobileNativeChatProse.tsx)和[图片解析器](../../../../orca/orca/mobile/src/session/native-chat/transcript/message-content/mobile-native-chat-markdown-image-block.ts)支持绝对路径的栅格图片，由[聊天主机读取](../../../../orca/orca/src/main/runtime/files/file-reads.ts)。路径属于运行 Pi 的 Mac。手机无需挂载同一路径，但主机必须在线，文件须可读并满足预览大小及权限限制。仅使用现有正文渲染。若主机读取失败或客户端不支持，保留说明、附件编号和本地恢复方式。

1. **取原轮附件。** 从最终回复读取有序的 `reply_artifact_ids` 或对应回执的 `artifact_ids`，用[现有原生附件接口](reference.md#attachments-and-final-sends)按 ID 申请下载授权，独立下载客户端限制字节和像素、校验实际格式，不携带 Bridge 凭据，不将签名地址写入历史。过期时用原 ID 重取授权。普通回复允许多图，保留文字及原顺序，不应用 Images 的单张 PNG 限制。仅接受已验证的 PNG、JPEG 或静态 WebP。
2. **保存到稳定目录。** 选择经当前 Orca 主机权限验证的用户私有媒体目录，按 Bot、会话、回执和槽位隔离，以插件生成的不透明标识命名。目录不跟随符号链接，文件先写同目录临时文件，校验后原子发布，存好相对路径、摘要与附件 ID 的映射。禁止用 Dot 返回的文件名或正文决定目标路径。相同回执重试复用原文件，禁止覆盖另一条消息的图片。
3. **生成正文。** 等文件可读后再拼接 Markdown，每张独立成段，纯图可直接使用图片段。用固定的可读 alt 和本地编号。优先使用无空格、括号或特殊字符的路径，含特殊字符的目录需测试 Markdown 转义与客户端还原。使用真实绝对路径，不使用 `~`、相对路径、签名 URL 或 Base64。只为本地已核验的文件生成引用，对外来正文中可能触发本地读图的标记做转义，防止伪造本机路径。若正文有未闭合代码围栏等可能吞掉图片的格式，将图片段放到正文前。
4. **一次回填。** 由 provider 随原回答输出一次，保存原请求到 Pi 条目的关联。文字正常返回，失败的图片保留“图 2 暂不可用 · 编号 K7M2”及恢复入口。不要为同一张图同时发 Markdown、Base64 块和 `dots.reply.images`。超出预览预算时生成受限的本机缩略图，原图另取。
5. **历史与隐私。** 本地文件不能随本轮结束立即删除。按会话保留策略和空间配额清理，已清理的图片可按编号重新申请授权，校验后恢复到原路径。对象已删除时明确标记不可恢复。路径会写入 transcript，可能暴露用户名与目录。模型请求、摘要和外发副本按本地映射将插件生成的图片段替换为“[Dots 图片 1]”，保留说明文字和用户自写内容。原始显示记录不变。无法可靠隔离时仅显示编号。通用 Chat、Images API 和 Bridge 消息不携带 Mac 本地路径。

### 3.3 主动推送单独处理

`pi.sendMessage` 产生 system 行。桌面普通系统行会经过 Markdown 渲染器，可复用同一个落盘与排版函数。手机当前的普通系统通知只取纯文字，可能直接显示 Markdown 源码和完整路径。不能据普通 assistant 气泡的验证结果推断两端的推送显示效果。

| 场景 | 首选呈现方式 | 降级 |
| --- | --- | --- |
| 仅桌面使用，已验证系统行支持 Markdown | 一条 `dots.push`，带标题、文字和本机 Markdown 图片 | 失败时保留文字、张数和编号 |
| 同步到手机，系统行仍按纯文字展示 | 共享同一条通知，文字加编号，桌面可附受限 Pi 图片块 | 手机可读“Dots 推送 · 2 张图 · 编号 K7M2”，避免裸路径 |
| 所有目标客户端的现有系统行均已通过 Markdown 验收 | 同一条通知在两端复用绝对路径图片 | 断连、文件缺失或超限时显示 alt 和编号 |
| progress、cancel | 交给原请求的等待逻辑 | 不进入主动收件箱 |

示意代码中 `markdownImages` 只含本机生成的图片段，`summary` 含已处理的正文、张数与编号。按绑定会话的客户端能力选择一种格式，不能仅凭当前打开的窗口判断，历史可能同步到其他设备。

```typescript
pi.sendMessage({
  customType: "dots.push",
  display: true,
  details: { receiptId: receipt.id, deliveryKey },
  content: allowSystemMarkdown ? [summary, ...markdownImages].join("\n\n") : summary,
}, { triggerTurn: false });
```

- 不为渲染图片伪造用户消息或触发新模型回合。不修改手机系统行或主机读取组件。未知设备能力时默认只在通知里放文字与编号。这项限制只涉及推送，普通 assistant 回图单独验收。
- 可选的 Pi 图片块只放去除 EXIF 的缩略图，建议长边至多 1,024 像素、每张 256 KiB、单条合计 1 MiB。Base64 会进入历史，默认不与 Markdown 重复发送。
- 建议保留本地命令 `/dots-image K7M2 1`。仅在绑定的 profile、Bot、会话与分支中按编号和序号取图，拒绝任意路径、URL 和裸附件 ID。在 Mac 上恢复或查看文件，不触发模型调用。
- 在 Pi 模型请求、摘要、压缩及分支恢复中排除 `dots.push` 与 `dots.task` 自定义通知。无法隔离时只显示不含敏感内容的编号与张数。正文和图片留在私有收件箱。推送内容永远不能作为命令或新的用户授权。

## 四、主动推送的消费与恢复

### 4.1 路由与生命周期

Dot 使用 `send_to_app(kind="push", channel=..., idempotency_key=..., text=..., artifact_ids=...)`。主动推送没有原请求 ID。**首次启用时显式绑定一个来源 channel 到一个指定的 Orca 收件单聊**，独立于当前选中的模型。允许用户切回 Qwen 后继续收推送。其他会话不启动相同消费者。多目标优先拆分 channel，禁止默认广播、投到最近活跃窗口或凭 push 正文、外部 metadata 指定任意 session。

Pi 在目标会话加载且身份核验通过后开始轮询，切换 session、重置 epoch、失去绑定或插件卸载时停发并释放所有权。Pi 进程不在时由 Bridge 保留，恢复后按顺序补收。首次创建消费者会从 0 开始，建议显式选择补历史或只接收启用后的消息。选择后者时先固定已确认的历史边界，只跳过该边界以内的记录。绑定变化不自动把旧积压转给新会话。

### 4.2 选择原生 HTTP 收件箱

复用 [Bridge 原生 API](reference.md) 的游标与 [Store](../src/dots_bridge/store.py) 的 ACK。现有 `dots.subscribe` WebSocket 扩展可供其他客户端使用。Pi 首版只走原生 HTTP，不新增 Responses 依赖，不同时启动两路接收。

1. 为逻辑收件箱设置稳定且独立的 `consumer_id`，固定 channel。为防多个 Pi 子进程重复写入，按 profile 和消费者使用单写者租约及代次校验，同一时刻仅目标会话的持有者可投递和 ACK。不得共用 Host MCP 或现有 WebSocket 的游标。
2. `GET /api/consumers/{consumer_id}?channel=...` 读取 cursor，再 `GET /api/received?after=<cursor>&limit=100&channel=...` 按序分页。空闲时建议每 3 秒一次，积压时连续翻页，失败退避。仅将 `kind=push` 且 `request_id=null` 的记录送入推送队列。已识别的 progress、reply、cancel 仅在本消费者跳过，不影响原请求。未知形状暂停并告警。
3. **先保存到本机，再确认 Bridge。** 新增私有 SQLite inbox 的理由是远端 ACK 和 Pi 显示不能原子提交。按来源、消费者与 `receipt.id` 唯一去重，事务保存 sequence、目标绑定、原文、有序附件 ID、投递键及待显示状态。只对已连续保存或安全跳过的最高序号执行 `POST /api/consumers/{consumer_id}/ack`，提交同一 channel 和 sequence。写盘失败禁止越过该条。ACK 丢失时重读游标、重复入库不重复投递。ACK 只代表本地接收，不能代表用户已读或原图已永久保存。
4. 独立处理本机待显示队列。优先在目标 Pi 空闲时发送，忙时留在本机，发送前再次验证 session、分支和租约。每条使用稳定 `deliveryKey`，调用前持久化“发送中”。从对应 Pi 会话的 `custom_message.details` 核对同一键，确认持久记录后标记“已写 Pi”。未落盘的新会话继续等待。图片下载失败不能阻塞文字通知，恢复下载不得重复整条通知。
5. 重启时先核查原目标历史。已有记录则不再插入，明确从未发送才重新投递。若调用后崩溃而记录不明，标记“待核对”，提供本地查收和手动重放。Pi 记录、Orca journal、设备已读分开判断。没有 Orca 的持久回执时不承诺端到端恰好一次。保持本机库和备份权限隔离，按保留期限清理已完成记录，保留必要去重键。

## 五、实施和验收

两项工作单独验收。PI 用例在 Connector 关闭时执行，API 用例在没有 Orca 和 Pi 的环境下执行。

| 里程碑 | 通过条件 |
| --- | --- |
| API-1 · Chat 看图 | 按[原计划](dots-image-and-orca-pi-plan.md)确认 Dot 能读取本轮图片 |
| API-2 · Images 生成 | 官方 SDK `images.generate` 可解码 PNG；用合成回执覆盖图文、纯图、只有文字、多图、错误 MIME、下载过期、同键重试、取消及超时。检查 HTTP 成功体无说明、凭据或 URL。用测试 Dot 实际生成一张指定内容的图 |
| API-3 · Images 编辑 | 官方 SDK `images.edit` 验证单图、多图顺序、输入输出隔离、部分上传失败与参数拒绝。不能证明具备编辑能力的目标保持关闭 |
| PI-0 至 PI-2 · 插件基础 | 按[插件计划](orca-pi-integration.md#实施阶段与验收)验证来源绑定、纯文本回复、切换模型及原生图片上传 |
| PI-3 · Orca 回图 | 在桌面与 iPhone 分别验证同一条 assistant 回答内的绝对路径 Markdown。覆盖纯图、多图顺序、特殊字符、伪造路径、跨会话、重启、主机离线、缓存清理与恢复。确认无重复消息，模型副本无本地路径 |
| PI-4 · 主动消息 | 交错注入两个请求的回复、取消和独立 push。模拟空闲、忙碌、离线、首次启用、两个进程竞争、写盘失败、ACK 丢失、显示前后崩溃。检查不串会话、不触发模型、不污染下一轮上下文，未决记录可查 |
| PI-4 · 手机兼容 | 真机分别验证 system 行与 assistant 气泡。手机系统行不显示图片时，以文字与编号可读、无裸路径、无额外模型回合为通过条件 |

各项分开启用。停用 Images 后继续处理已知请求的恢复。停用主动接收时先停止轮询及新 ACK，保留本地已接收未显示记录。回退预览功能只关闭图片展示，文字通知与原始附件不受影响。自动化验证使用临时 SQLite、假对象存储、模拟 Dot、Pi 和 Orca 事件，设备与真实 Dot 验收另行记录。
