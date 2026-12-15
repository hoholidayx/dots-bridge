# Orca 原生单聊接入 Dots Bridge 的 Pi 扩展设计

**独立 Pi 扩展 `pi-dots` 已完成 PI-0 本地核验、PI-1 桌面单聊文字和 PI-2 双图实测。** 在指定 Bot 的原生单聊中，用户能手动从 Qwen 切到 Dots，再切回 Qwen。对话模式只向 Dot 发送可验证的本轮原文及图片。Pi 在原分支保留问答，切回 Qwen 后可以接着讨论。[异步派单](#async-delegation)仍在规划中。

## 接入边界与安装

- **Orca 零改动。** 使用当前桌面端、手机端和主机进程已有的 Pi RPC、会话环境与消息展示。只读已提交的 journal 和受控附件，不写 Orca 数据库、不增加 RPC 字段、不注入主机代码、不安装旁路服务。也不修改 Pi 核心。兼容不了的场景明确拒绝或降级显示。
- **原生 Bridge 直连。** 扩展只调用现有 `/api/*` 及附件授权指定的对象存储。文本需要可用的 Bridge、目标 Dot 订阅和内网 HTTPS 入口。图片另需附件存储。收推送另配固定消费者和收件单聊。无需 OpenAI Connector、OpenAI SDK、Chat 或 Images 接口。可独立于[通用 API 工作](dots-image-and-orca-pi-plan.md#api-images)开发、部署及回退。
- **安装路径。** `package.json` 的 `pi.extensions` 声明 `./src/index.ts`，随包提供配置样例和安装卸载说明。优先使用目标 Bot 工作区已有的 `.pi/extensions/pi-dots/` 发现机制，验证实际工作目录、项目扩展信任设置和 RPC 模式下的加载结果。若使用账号级目录，按目标进程的 `PI_CODING_AGENT_DIR` 定位 `extensions/pi-dots/`，未覆盖时才用默认目录。只选一个安装位置。账号级加载也必须按 workspace 和 Bot 限定生效范围。[Pi 扩展发现](../../../../pi/pi/packages/coding-agent/docs/extensions.md) · [Orca 的 Pi 账号目录](../../../../orca/orca/src/main/pi/rpc/launch/rpc-launch-resolution.ts)
- **配置与隔离。** CC Switch 管理模型目录和地址，私网部署省略 `apiKey`。扩展引用 Pi 已加载的 Dots 连接，在工作区配置 channel、订阅、超时和可选功能。确认网关映射和会话归属后使用同一站点的原生路径。将 outbox、inbox 和下载缓存存入插件自己的用户私有目录，不混入 Orca 数据库或 Git。模型目录探测只提供静态模型信息，不开消费者、不发送消息。
- **停用。** 先停止新外发和消费，再切回原模型，禁用或移除插件并重新加载 Pi。保留未决请求和已确认收件记录。停用不改变原生 Bridge 或通用客户端。

## 证据范围

| 依据 | 已知结论 |
| --- | --- |
| 本次静态核对 | Orca `c32280911`、Pi `046b6e9d5`（coding-agent 1.8.0）、Bridge `5fb4d0d`。下文的源码链接按这三个版本阅读。 |
| 已有 Mac 验证记录 | Node 的 `node:sqlite` 以 `DatabaseSync` 的 `readOnly: true` 打开 Orca 的 WAL 数据库，能读到已提交记录。既有抽样覆盖 4 个会话、24 条纯文本消息，未采到附件实录。本次仅引用汇总。 |
| 待验收 | 扩展尚未安装到目标 Bot。iPhone 首轮的端到端关联、手机模型选择界面、两种附件轨道、并发与重启恢复、长历史下的压缩策略，都需要后述夹具或测试设备验证。 |

## 一条消息的往返

```mermaid
sequenceDiagram
    participant U as iOS 或 Desktop 原生单聊
    participant H as Mac 上的 Orca
    participant J as Orca journal
    participant P as Pi RPC 与扩展
    participant B as Dots Bridge
    U->>H: agentSession.send
    H->>J: 事务提交原始 admission_body_json、附件引用及适用的 claims
    H->>P: handover 后发送 prompt，含 message 和 images
    P->>J: input hook 只读核对本轮来源和交付证据
    Note over P: Dots provider 核对绑定，先写本地 outbox
    opt 有输入附件
        P->>B: POST /api/artifacts/uploads
        Note over P,B: 按授权向对象存储做 signed PUT
    end
    P->>B: POST /api/messages
    B-->>P: request_id
    P->>B: 按 request_id 获取或恢复结果
    B-->>P: Dots 最终文本
    P-->>H: 正常 assistant 消息，Pi 持久化
    H-->>U: 原单聊显示回复
```

手机和桌面都把原生发送交给 Mac。新建会话若由 `agentSession.create` 携带首条消息，主机也经 `performSend` 记录该输入。受理事务保存 `JSON.stringify(input.body)`，同时处理队列归属和受管附件的 claim，随后才派发给 provider。handover 阶段可能在原文之前拼入中止轮的历史、provider 交接说明或随轮上下文。[手机发送](../../../../orca/orca/mobile/src/session/native-chat/agent-session/mobile-structured-agent-session-send.ts) · [桌面发送](../../../../orca/orca/src/renderer/src/components/native-chat/session/structured/delivery/structured-agent-session-send-attempt.ts) · [首条消息](../../../../orca/orca/src/main/native-chat/agent-session-wire/acquisition/structured-agent-session-create-founding.ts) · [受理事务](../../../../orca/orca/src/main/native-chat/agent-session-journal/journal-domain-submission-admission.ts) · [handover](../../../../orca/orca/src/main/native-chat/agent-session-wire/delivery/structured-agent-session-handover.ts)

Orca 在主机内把 `clientMessageId` 与待确认的派发关联起来。写给 Pi 的 prompt 帧含 `type`、`message`、`images`，流式排队时还可能有 `streamingBehavior`。Pi RPC 通用的可选 `id` 用于命令应答。现有路径没有把每条 Orca 消息的 ID 带入 Pi 的 `input` 事件。该事件可以在 RPC preflight 回答之前运行，所以插件不能等待 `dispatch_state='accepted'` 再放行，两端可能相互等待。[Orca 派发](../../../../orca/orca/src/main/pi/rpc/rpc-message-dispatch.ts) · [Orca 对待确认帧的处理](../../../../orca/orca/src/main/pi/rpc/prompts/rpc-prompt-delivery.ts) · [Pi RPC preflight](../../../../pi/pi/packages/coding-agent/src/modes/rpc/rpc-mode.ts)

## 如何确定当前用户消息

### 首轮定位与个人输入

Orca 在结构化子进程启动时注入 `ORCA_AGENT_SESSION_ID` 和 `ORCA_STRUCTURED_SESSION=1`，已安装的 Mac 应用环境还提供 `ORCA_USER_DATA_PATH`。首轮就能定位 `<ORCA_USER_DATA_PATH>/agent-session-domain.db` 和 Orca session，无需等待 Pi 生成 transcript 或回填 provider handle。扩展将 profile 与预先绑定的本机实例、Bot workspace 核对，使用短只读事务读取含已提交 WAL 的一致快照，不迁移、写回或 checkpoint Orca 数据库。缺少定位信息、WAL 快照不可读或版本不受支持时，Dots 显示本地错误。[启动环境](../../../../orca/orca/src/main/runtime/agent-session/environment/structured-session-child-env.ts) · [数据库命名](../../../../orca/orca/src/main/native-chat/agent-session-journal/database/journal-host-database.ts) · [表结构](../../../../orca/orca/src/main/native-chat/agent-session-journal/database/journal-domain-schema-001.ts)

| 本机数据 | 对本轮的用途 |
| --- | --- |
| `journal_chat_state` | 用注入的 `session_id` 查出 `workspace_id`、当前非空 `epoch`、fence 和队列变更边界。workspace 必须与指定 Bot 的单聊绑定一致。 |
| `agent_session_records` | 用同一 session 的 `record_json` 交叉核对 `sessionId`、`location.workspaceId`、本机执行位置、`provider=pi` 和当前运行代次。已有 Pi handle 可作佐证。群聊、其他 Bot、子代理和远程执行不在绑定范围。 |
| `journal_submission_attempts` | 按 session 和 epoch 读当前尝试的 `message_id`、`item_id`、`current`、`admitted_personal`、`payload_json.source.kind`、`admission_body_json`、handover 和队列来源。`message_id` 对应该次发送的 `clientMessageId`。重试、取消、替代记录用于排除旧尝试。 |
| `journal_items` | 用同一 session、epoch 和明确的 `item_id` 核对归属、角色、修订和可见状态。展示项会投影或变化，发送正文始终取自已绑定的 admission。缺失原文不能用展示文本补齐。 |

只有 `current=1`、`admitted_personal=1`、`source.kind='user'`，且原始 body 为 `kind='message'`、`role='user'` 的个人输入才有资格发送。核对 Orca 按传输来源标注的 `typedBy`，仅接纳原生单聊中桌面 `by='host'` 或 Orca 配对设备 `by='device'` 的个人输入，插件不另设设备名单。设备显示名、账号自述和正文里的身份声明都不能授权。拒绝 `by='agent'`、缺字段、未知来源，以及自动化、群组、邮件、命令或工具代发。仅有 `admitted_personal=1` 仍可能是兼容旧记录的结果。[发送入口](../../../../orca/orca/src/main/runtime/rpc/methods/structured-sessions/conversation/structured-agent-session-send-compatibility.ts) · [传输来源](../../../../orca/orca/src/main/runtime/rpc/callers/rpc-caller-typed-by.ts)

### 从 input 到 provider 的关联规则

1. **圈定可能的派发。** 对话模式仅在已选 Dots 且实际收到 `input.source='rpc'` 时取证。启用 PI-5 后，常规模型下的 RPC 用户轮也可在本机保留仅本轮有效的输入绑定，供派单工具复核。普通对话照常继续，绑定本身没有外发权限。在同一短快照内核对活动 epoch、当前 fence、该尝试的受理及 handover 证据，例如 `facts_json.handover` 的 fence 和交付位置。`pending` 仍可参与核对。排队消息还要从 `admission_family_id` 追到 `journal_queue_cards`，核对单卡的修订、状态和 `consumedAs`。辨认编辑、撤回、已结束、旧代次及 `facts_json.admission.batchMessageIds` 所示的多卡合并。如果一条来源不明或已取消的派发也可能产生眼前的 input，就有歧义。
2. **逐字核对。** 按该版 `preparePiRpcPrompt` 的规则，将原始 body 中非空 text blocks 保序、以换行连接为 `T`。无前缀时验证 `input.text === T`。有前缀时，仅在该次派发有匹配的 handover 证据、属于已知前置形态且 `input.text.endsWith(T)` 精确成立时接受。保留空格、换行、Unicode 及用户自己写的标记。不得靠分隔符、宽泛正则、trim 或截取最后一段恢复原文。附件占位按下一节单独解析。纯附件时空后缀毫无区分力，必须以同轮附件及派发证据完成关联。[原始 blocks 与前置边界](../../../../orca/orca/src/main/native-chat/agent-session-wire/delivery/structured-agent-session-handover-dispatch.ts) · [Pi 帧构造](../../../../orca/orca/src/main/pi/rpc/prompts/rpc-prompt.ts)
3. **只认领一条。** 同时满足来源、正文、handover、队列及附件证据，且仅有一个可能的消息身份，才建立绑定。允许用序号或游标缩小读取范围，边界不能排除其他可能候选时停发。禁止按最新行、最大序号、时间最接近或游标后的第一条认领，禁止把游标后的积压批量消费。只可在有限时间内重读可能已提交的证据。相同正文并发、后缀相互包含、取消与迟到输入交错、重试归属未知、stale fence 或 epoch 变化无法消歧时，上传和消息提交均为零。
4. **把绑定交给本次模型调用。** hook 保留候选并让 Pi 继续处理输入。到实际用户轮，再将 Orca 的 `(session_id, epoch, message_id)`、有序附件摘要与 Pi session、分支和新接纳的用户条目绑定。可在请求期 `context` 的内存副本上用对象身份（如 `WeakMap`）关联一次性调用凭条，由专用 provider 在 `streamSimple` 入口核销。此交接须用 1.8.0 夹具验证，复制丢失关联、排队合流、模型切换或分支变化一律拒发。禁止用全局“最近一次 input”槽位。Pi 的 input runner 会捕获 hook 异常，因此 provider 必须独立检查凭条、活动代次及取消信号。没有已绑定当轮就返回本地错误，不回落到 Pi prompt、历史末条、OpenAI 入口或另一模型。[Pi 输入与请求期接口](../../../../pi/pi/packages/coding-agent/src/core/extensions/types.ts) · [hook 调用和异常处理](../../../../pi/pi/packages/coding-agent/src/core/extensions/runner.ts)

**插件能掌握的证据边界。** Orca 内部的 `prependedContextOf(own, sent)` 能记录前置 block 数或字符数，Pi 的 `input` 事件却没有这些字段或 `clientMessageId`。扩展只利用现有只读证据，不假设能取得主机内存里的原文边界。Pi 的 `emitContext` 会先执行 `structuredClone`，不能直接用 input 对象身份贯穿整个调用。请求期绑定能否传到 provider 是 PI-0 要验证的问题。若复制、排队或重试导致关联丢失，显示“无法确认本轮原文，未发送至 Dots”，不换通道补发，也不要求修改 Orca。

## 输入附件

| 来源 | Orca 已有行为 | 扩展的取证与读取 |
| --- | --- | --- |
| 受管附件 | 主机存放于 profile 的 `agent-session-attachments/<uploadId>/<name>`。上传有开始、追加、提交步骤。受理事务按条件建立 `agent_session_attachment_claims(upload_id, session_id)`。DB 中是引用与归属，字节在文件里。 | 从本条 admission 的块或 Orca 生成的文件引用出发，核对当前 session 的 claim 和已提交文件。仅有一个旧 claim 不能证明文件属于本轮。 |
| iPhone 临时图片 | 图片选择或粘贴可走 `clipboard.saveImageAsTempFile`，草稿保存主机 path，手机另有预览 URI。主机有短期、按客户端记录的路径来源，此轨道不保证有受管附件 claim。 | 优先用本轮 Pi 已接收的 `input.images`。临时引用还需与该次手机派发绑定，只能用插件已能读取并证明来源的受控引用核验。不得把整个系统临时目录放入白名单，也不得用手机预览 URI 找图。 |

Orca 将支持的本地 `image-ref` 验证后编码为 Pi 的 `images`。扩展按本轮**顺序、数量、MIME、解码后的字节数及 SHA-256**逐一核对 admission 引用的受控文件或已有的可信摘要，上传核实过的同一份字节。手机可能把一张长图分成多块，计数以实际入轮的块为准。没有预期摘要且无法安全读取原引用、图片曾被替换、来自前缀或数量不符时，整轮停止。纯图在关联成功后可使用空正文。[受管附件与 claims](../../../../orca/orca/src/main/native-chat/agent-session-attachments/agent-session-attachment-claims.ts) · [手机图片上传](../../../../orca/orca/mobile/src/session/native-chat/composer/attachments/mobile-native-chat-image-attachment.ts) · [临时文件写入](../../../../orca/orca/src/main/window/clipboard/clipboard-image-temp-file.ts)

文件读取限于受控目录中、与该次提交绑定的普通文件。校验目录归属和逐级路径，拒绝路径穿越、symlink、未提交的临时文件及任意 URL。打开时避免跟随链接，按已打开的文件句柄复核身份、大小和内容签名，再从同一份受限字节计算摘要与上传。Orca 的内联图片类型为 PNG、JPEG、GIF、WebP，扩展只开放其中已验收的 MIME。大小适用 Orca、Pi、扩展本地预算与 Bridge 的最小限额，读取和 Base64 解码前先检查预算。[Orca 受控路径](../../../../orca/orca/src/main/native-chat/agent-session-attachments/agent-session-attachment-references.ts) · [内联图片类型](../../../../orca/orca/src/shared/native-chat/input/composer/agent-inline-image-types.ts)

本期只支持可验证的图片。PDF 等普通文件、无法区分的附件占位、缺失或来源不明的引用均整轮拒绝，不能丢附件后单发文字。若 Orca 在构造 Pi 帧前已经拒绝，插件不会收到 input，也不绕过宿主限制。手机临时图片无法验证时提示改用已验收的受管图片入口。输出图片在下文单独处理。[手机文件引用](../../../../orca/orca/mobile/src/session/native-chat/composer/attachments/mobile-native-chat-file-attachment.ts) · [适配器的准备失败路径](../../../../orca/orca/src/main/pi/rpc/rpc-message-dispatch.ts)

## Bridge 原生请求与恢复

**发送边界。** 专用 provider 只用绑定的正文、已验证附件和配置的目的地构造请求。传给本机模块的 Pi 上下文可供它核对调用归属，发给 Bridge 的字段只按 `MessageInput` 白名单生成。`MessageInput.text` 定义了 `max_length=16000`，按 Unicode 码点计数。每条最多 **4 个互异的 artifact ID**，每个文件最多 **20 MiB**。空字符串须有附件，纯空白文本不合法。超限直接报错，不截断、拆单或丢附件。启用时将 channel 和目标 subscription 绑定到 Bot。若只配置了 channel，先按原生规则唯一匹配并固定目标 ID，避免恢复时路由到新订阅。[原生消息模型](../src/dots_bridge/models.py) · [附件协议](../src/dots_bridge/artifacts.py) · [订阅匹配和请求指纹](../src/dots_bridge/bridge.py)

| 时点 | 持久 outbox 与网络动作 |
| --- | --- |
| 身份已确认，尚未联网 | 在扩展私有的本机 SQLite 中，以 `(session_id, epoch, message_id)` 建唯一记录。用固定命名空间和该三元组的无歧义编码计算稳定 `idempotency_key`（例如 SHA-256 十六进制，键长不超过 128）。保存当时的目的地、精确正文、附件有序清单、长度与摘要。必要的恢复字节放入同权限的私有暂存区。同键但正文、附件或目的地不同即冻结。 |
| 预留与上传附件 | 每个槽位从消息键和位置派生独立的上传幂等键。向 `POST /api/artifacts/uploads` 提交固定的 basename、`size_bytes`、`content_md5`（原始 MD5 摘要的 Base64）、`content_type` 和上传键。持久化返回的 `artifact_id`。若为 `pending`，按全部 `required_headers` 向授权的 `upload_url` 做 signed PUT。内网请求免密，签名 URL 不入日志。若为 `ready` 则复用该 ID。 |
| 提交消息 | 全部附件完成后，先落盘并冻结最终请求体，再 `POST /api/messages`。字段为 `text`、有序 `artifact_ids`、`channel`、已绑定的 `subscription_id`、固定 `metadata`（默认空）和消息键。正文与附件的身份、epoch 和取消状态在外发前复核。Bridge 的 202 表示请求入队，随即落盘 `request_id`。 |
| 等待与恢复文本 | 用 `GET /api/messages/{request_id}` 读终态和 `reply`。需要进度或断线恢复时用 `GET /api/messages/{request_id}/responses?after=<sequence>`，按本请求的 receipt sequence 去重并持久化进度。只将最终 `reply` 映射成一条 Pi assistant 文本消息。进度不当作 token，`cancel`、过期及投递失败结束该次等待。如有图片，保留有序的 `reply_artifact_ids`。纯图回复在原轮文本中输出 Markdown 图片，取图失败时提供附件编号。 |

上传授权或 PUT 的 ACK 丢失，以原参数、原上传键续取同一 ID。重复 PUT 遇到 `412` 时，沿用该 ID 交给 Bridge 在提交消息时核验对象。消息 POST 的 ACK 丢失或进程重启，若尚无 `request_id` 且原轮仍可证明有效，**原样重发已冻结的同一份 payload，包括全部 artifact IDs 及顺序**。若已有 `request_id` 就只查询该请求。Bridge 按键与请求指纹返回原记录，内容改变会以 `409 idempotency_conflict` 拒绝。缺失、被移除或冲突都不更换键或新建 artifact 绕过。[原生路由](../src/dots_bridge/app.py) · [存储端幂等](../src/dots_bridge/store.py) · [上传重试约定](reference.md) · [按请求恢复的客户端实现](../src/dots_bridge/client.py)

同一键由 outbox 事务认领，记录持有代次，并用条件更新挡住已失效的 worker。Pi abort 或 Orca 撤回使本地凭条失效，停止新提交与回填。若网络请求已经发出，保留其送达不确定性，本地 abort 不能证明 Bridge 已撤销请求。已知 ID 的迟到结果仅归原轮。回复先记入 outbox，再由原 Pi 分支正常消费，可用 `AssistantMessage.responseId` 承载 Bridge 请求 ID，配合用户条目和回复条目核对重启边界。若无法判断 Pi 是否已持久化回复，暂停回填，避免重复写历史。outbox 仅保留恢复所需的数据，以当前用户权限隔离，按恢复期限清理正文和暂存字节，保留必要的去重记录。

## 回复图片与独立推送

- 原轮由 provider 完成。插件把最终回复的图片校验后保存到 Mac 稳定目录，在同一条 assistant 正文内按序插入 `![Dots 图 1](/绝对路径/01.png)`，不再追加第二条消息。模型请求副本去掉本机路径。
- 主动消息没有请求 ID，走独立的 `dots.push` 收件箱，使用 `pi.sendMessage`、`display: true` 和显式 `triggerTurn: false`。系统行通过 Markdown 验收后才嵌图，同步到不支持的手机时保留文字与编号。
- 仅用 `/dots bind`、`/dots unbind` 管理一个收件单聊。禁止自动换绑或广播。绑定与在线租约独立，后续可关联 Orca Bot。按固定 channel 和独立 consumer 顺序读取，私有 inbox 落盘后才 ACK。切回 Qwen 不改变收件目标。插件离线时由 Bridge 保留未确认记录。
- [删除与恢复规则](dots-image-output-and-push.md#binding-lifecycle)以同一 profile 的已提交记录为准。原会话存在而 Pi 不在线时保留绑定。匹配持久删除标记且原记录已移除时，按绑定代次撤销旧目标。数据缺失或矛盾时暂停并复查。检查在获准的会话加载、恢复、绑定命令和收件过程中执行，所有进程离线时延后处理。
- 首绑不重放历史，解绑后 VPS 继续接收。同范围重新绑定只显示一条积压汇总。主动推送的绑定变更不转移 PI-5 任务结果。
- [详细方案](dots-image-output-and-push.md)列出 Pi 历史与模型上下文隔离、桌面及手机显示差异、原图授权、崩溃恢复和设备验收要求。

## 同一份 Pi 历史上的模型选择

**手动切换是 MVP。** Orca 的 agent 始终是 Pi。CC Switch 配置专用 Dots Provider 和标准 `openai-completions` 模型。扩展在 Pi 恢复会话前通过 `registerProvider` 叠加相同协议的 `streamSimple` 和运行时 `apiKey: ""`，保留模型列表和地址。移除扩展后，Pi 自带的 Chat 路径可能要求在客户端配置占位值，且没有本机原文核验。Pi RPC 的 `get_available_models` 枚举已加载模型，`set_model` 用 provider 和 modelId 在当前 session 切换。Orca 的模型选项适配器调用这两个命令，手机端通过 `agentSession.setOption` 提交选择。源码已核实这条调用链。指定 Bot 加载扩展后，手机目录能否看到 Dots、首轮能否选中、选项应答和实际执行模型是否一致，仍需真机验收。[Pi RPC](../../../../pi/pi/packages/coding-agent/src/modes/rpc/rpc-mode.ts) · [Orca 模型目录](../../../../orca/orca/src/main/pi/rpc/options/rpc-model-options.ts) · [Orca 选项映射](../../../../orca/orca/src/main/pi/rpc/options/rpc-options.ts) · [手机端选择](../../../../orca/orca/mobile/src/session/native-chat/input/session-options/use-mobile-structured-held-option-picks.ts)

在同一 Pi session、同一活动分支上，`setModel` 追加 `model_change`，用户与 assistant 消息经 `SessionManager.appendMessage` 写入一份持久 transcript。Qwen → Dots → Qwen 无需另建聊天或复制历史。Dots 的 provider 只投递本轮绑定内容，不发送 Pi 的历史、system prompt、工具定义及结果、技能、摘要或 Orca 前缀，也不把 Dots 文本解释成工具调用。切回 Qwen 后，它照常读取 Pi 当前分支的有效历史，包括 Dots 的问答，并遵循既有压缩策略。各模型的 KV 缓存独立。Dots 自身会话可以有自己的上下文，Bridge 的 `request_id` 用于关联请求和回复，不能据此推断 Dots 与 Pi 的历史同步或隔离。[Pi 会话写入与模型切换](../../../../pi/pi/packages/coding-agent/src/core/agent-session.ts) · [持久会话与分支](../../../../pi/pi/packages/coding-agent/src/core/session-manager.ts)

**模型只做手动选择。** 本期不注册虚拟模型。只有带有效用户轮绑定的 Dots provider 调用可以新建对话消息。重试只能恢复同一请求，工具续轮、直接调用、预热、摘要和压缩均不能新建 Dots 对话请求。派单使用下述独立授权和提交路径。

**压缩有独立的触发点。** Pi 在请求前和回复后按模型窗口检查阈值。PI-0 本地实现保留这两个检查和手动压缩，在指定 Dots 模型的 `session_before_compact` 返回空摘要及 Pi 准备的 `firstKeptEntryId`、`tokensBefore`。Pi 跳过摘要调用，长历史不会作为一条 user 外发。完整记录仍在 JSONL，切回 Qwen 只看到截断后保留的部分。若分支切换要求摘要，`session_before_tree` 取消并提示切换常规模型。Qwen 自身按原设置压缩。单轮输入上限独立于 Pi 窗口。[Pi 阈值与摘要调用](../../../../pi/pi/packages/coding-agent/src/core/agent-session.ts) · [压缩设置与模型覆盖项](../../../../pi/pi/packages/coding-agent/docs/compaction.md)

**PI-0 与 Connector 的保护相互独立，均已离线验证。** pi-dots 保持本地 hook 和一次性用户轮绑定，不需要新增 header、metadata 或模型配置。目标 Bot 启用前须确认 hook 实际生效。若要求历史不出本机，插件缺失、被替换或路由校验失败时应停用该 Dots 路由。正常用户请求以 user 收尾，历史工具结果可以保留。不要将工具续轮或助手占位改写为 user。

没有插件时，Pi 会将历史发给代理和 Connector。线上 0.7.5 的共享 Chat 默认拒绝[已识别的 Pi 1.8 摘要](reference.md#pi-compaction)和可辨认的残缺格式，未识别的变体仍有外发风险。仅在接受截断的专用旧客户端实例使用 `--pi-compaction empty`。该设置不会影响本地 hook，pi-dots 不依赖它。

<a id="async-delegation"></a>

## PI-5 异步派单

**计划中。** 2026-12-15 已卸载旧 Orca 工作台，并移除 Novia 的旧扩展和 Skill。新插件沿用两个工具名，直接访问 [Bridge 原生 HTTP 路由](reference.md)。不启动旧 worker，不读取旧任务库，不依赖宿主 MCP、OpenAI Connector 或推送消费者。首版支持文本派单与结果附件，模型选择保持不变。

| 操作 | 行为 |
| --- | --- |
| `dots_delegate({text, title?})` | 在启用派单的 Novia 单聊中，用户明确要求交给 Dot 时提交。正文最多 16,000 字符，标题仅供本地识别。返回 `task_id` 和当前状态，收到 Bridge 的 202 后标为已入队。Pi 可继续本轮，不等待 Dot 完成 |
| `dots_result({task_id})` | 核验原会话归属，再查询已关联的请求。返回当前状态、进度、最终正文、有序附件 ID 或失败原因。允许重复查询，查询永远不新建请求 |
| 终态通知 | 原会话空闲后用 `pi.sendMessage` 显示 `dots.task`、任务编号及状态，设置 `display: true` 和 `triggerTurn: false`。不自动发起模型回合。结果按需查询，附件沿用已验收的预览与下载流程 |

### 授权与任务归属

1. 仅在已绑定的个人单聊开放工具。对派单也核验本轮受理记录，允许 Novia 在常规模型下发起。例如“交给 Dots 调研 A 的兼容性”可将“调研 A 的兼容性”作为本轮任务正文。模型改写任务或增加上下文时，先向用户展示实际待发文本并取得确认，将确认轮与待发正文摘要及目标绑定。无法验证委托或正文范围时停止。禁止自动转发完整历史、工具输出、系统注入或未授权附件。
2. 为避免模型重试改换工具调用 ID 后重复派单，在 Bot 和工作区内沿用对话 outbox 的 `(session_id, epoch, message_id)` 唯一键，记录原分支和授权范围。首版每条授权只交办一项任务。复用 outbox 事务，阻止同一轮又由 provider 直发。生成本地 `task_id` 和稳定的派单幂等键，先保存冻结载荷，再提交 `POST /api/messages`。重入返回原任务，载荷变化则拒绝。后续同文的新授权可建立新任务。
3. 将返回的 `request_id` 与本地任务绑定。202 只证明已入队。提交响应丢失时返回原任务编号和待核实状态，仅在授权仍有效时使用原键和原载荷恢复提交。已知请求 ID 后只读查询。停止本地等待不宣称远端取消。取消、过期、失败及记录已清理须分别提示，不自动重派。

### 收件、离线和回退

- **按请求查任务。** 用 `GET /api/messages/{request_id}` 检查状态，按需用 `GET /api/messages/{request_id}/responses?after=<sequence>` 补进度和终态。按请求保存进度位置。凭本地绑定路由，禁止跨会话查阅或根据外部正文指定收件人。PI-4 只消费独立推送，两个入口复用显示、去重和附件逻辑，各自维护读取位置。
- **只通知原会话。** 扩展离线时不运行轮询，Bridge 按保留策略保存结果。原会话恢复后补查未决请求。忙时排队，切换模型不改变归属。切换分支、重置 epoch 或身份失效时暂停通知，不转投当前窗口。以任务和终态生成稳定的投递键，写入前记账，恢复时对照 Pi 历史。无法确认是否写入时保留查询入口，避免重复通知。无法证明投递目标时仅支持手动查询。
- **分开停用。** 停止新派单时保留原任务查询。完全停用插件时停止轮询与通知，保留已提交任务的恢复记录。再次启用只恢复原任务，不重发历史内容。

## 模块与启停

以下是拟建的扩展内部边界，本设计不要求新增服务进程。

| `pi-dots/src/` 内的模块 | 职责 |
| --- | --- |
| `index.ts`、`routing.ts` | 在目标 Pi 环境识别已配置的模型并加载 hook，读取启用范围及兼容版本。处理手动选择、重试归属和压缩策略。 |
| `journal.ts`、`binding.ts` | 只读查询目标会话，按版本解码来源、handover 和队列，关联一次 input 与一次调用，处理取消和分支失效。 |
| `attachments.ts` | 解析受管和临时引用，验证同轮图像并拒绝不支持的文件，输出有序、可重复读取的字节清单。 |
| `outbox.ts` | 持久保存消息键、上传参数与 IDs、冻结的请求体、Bridge 请求及 Pi 回复归属，负责并发认领和恢复。 |
| `delegation.ts` | 注册派单与查询工具，核验授权，维护任务和原会话、Bridge 请求的映射，按请求补查并提交终态通知。 |
| `inbox.ts`、`display.ts` | 管理收件目标与轮询租约，复用 journal 只读检查核实删除，按代次隔离旧进程。独立消费回执、去重、确认和恢复。构造纯文字通知或带预览的自定义消息，核对显示目标与历史记录。 |
| `native-client.ts`、`provider.ts` | 向 Bridge 申请上传授权，向对象存储传送字节，提交消息并按请求查询。provider 消费本次绑定，将最终文本或终止错误转换为 Pi 的标准流事件。Bridge 和 store 继续负责服务端投递、完成、取消及去重。 |

按 Bot 配置总开关，默认关闭。按里程碑开放手动纯文本、已验收的图片来源、回复预览、推送和异步派单。启用前匹配 Orca/Pi 版本、DB 的 `user_version` 与所需列、来源和 block 形状、Bridge 原生协议。此版 Orca 的 domain schema 版本为 2，源码允许在不增加该值的情况下新增列。仅看版本号不足以证明兼容。未知来源、缺列、协议变更、目录探测进程缺少会话绑定，均不能触发网络发送。[Orca schema 迁移](../../../../orca/orca/src/main/native-chat/agent-session-journal/database/journal-domain-migrations.ts)

回退时先停止新认领，使未发凭条失效并保留已提交请求的恢复记录，再显式选择 Qwen 或停用扩展。恢复 session 时重新核对实际选择。升级中断的请求沿用原目标、键和序列化格式。停用期间不自动重放积压，也不把失败的 Dots 输入改投其他模型。诊断只记录阶段、拒绝原因、计数和本机脱敏关联值，省略正文、附件内容、本地路径、设备标识、签名 URL 和鉴权材料。

## 实施阶段与验收

按[总计划](dots-image-and-orca-pi-plan.md#交付计划)分步交付。下表列出各阶段的验收目标。PI-1 的实际桌面切换使用 DeepSeek V4.1 Flash，Qwen 用于离线测试。PI-2 已核对桌面有序上传，手机临时图片仍不支持。增强路径关闭 Dots 的 Connector，断言插件只请求原生接口。移除插件后再开启 Connector，验证相同模型配置可通过 `/v1/chat/completions` 发起标准请求。两种模式下其他模型都沿用原配置。模拟对象存储仅接收授权的上传下载。

| 里程碑 | 实施任务与放行条件 |
| --- | --- |
| PI-0 · 本地只读验证 | 用临时 SQLite、合成 WAL 与真实 Pi 扩展调用链试跑。再在目标 Bot 用合成文本验证插件自动发现、模型可选、目录探测无外发。将出站替换为内存回调，逐项断言受理原文、消息身份和实际 provider 调用一致。正常首轮及注入轮必须能成功，歧义轮必须拒绝。不能以全部拒发作为通过 |
| PI-1 · 纯文本 MVP | 打通原生发送、等待、取消和恢复，验收 Qwen → Dots → Qwen。无附件存储时也能独立安装、使用和卸载。把验证通过的版本范围及暂不支持的来源写入安装说明 |
| PI-2 · 图片输入 | 独立走原生上传与有序附件 ID。分别验收桌面与手机的图片来源，缺少证据时只关闭该来源。未启用图片时收到带图请求也必须整轮提示 |
| PI-3 · 回图 | 验证原生最终回执、Mac 绝对路径 Markdown、同一条回答内的多图及失效恢复 |
| PI-4 · 推送 | 启用独立消费者，验证单会话互斥绑定、解绑后停止接收、离线补收和换绑汇总。覆盖删除前进程退出、重启时核实删除、待核实绑定人工解除、空闲、忙碌、切模型与历史去重。手机系统行不支持图片时稳定展示文字和编号即可 |
| PI-5 · 异步派单 | 在推送关闭、旧工作台未安装时，验证派单后主会话能继续。覆盖未授权零投递、同轮双发拦截、丢 202 后更换工具调用 ID 重试、并发乱序、跨会话拒查、离线恢复、纯附件回复及终态只通知一次。推送开启后再验证 push 不结束任务、任务不写入推送会话 |

PI-3、PI-4 和 PI-5 共用的展示与恢复用例见[回图及主动消息设计](dots-image-output-and-push.md#pi-display)。以下为跨里程碑回归清单。

| 场景 | 通过条件 |
| --- | --- |
| iPhone 首轮与 Desktop 对照 | 新建目标 Bot 单聊，在尚无 Pi 历史或已知 handle 时定位正确 session、epoch、来源。手机可选 Dots，首轮只产生一个预期请求，原窗口显示一条最终文本。另一个 workspace、设备或 agent 来源产生零上传、零消息。 |
| 排队同文、取消和重试 | 注入相同正文两条、相互为后缀的正文、晚到的取消、重试、编辑和批量发送。可证明唯一时只消费对应 ID，歧义时零外发。暂停 accepted 应答仍可依据派发前证据作出决定，无阻塞环。切 epoch 或替换子进程后旧凭条失效。 |
| 丢 ACK 与重启 | 分别在预留、PUT、消息 POST、收到回复及写回 Pi 的边界中断。恢复后对比上传键、artifact IDs 及顺序、消息键和完整请求体。Bridge 仅有一个逻辑请求，回复只归原轮。已写入 transcript 的回复不重复追加。 |
| 附件成功与失败 | 测试受管图片、iPhone 临时图片、纯图及普通文件。比较入轮图片与上传字节摘要。覆盖缺文件、错 claim、临时路径无来源、哈希不符、symlink、URL、第五件、超限以及 PDF 在 adapter 先行拒绝。预检失败零上传，上传阶段失败不创建消息，不漏掉附件后继续发送。 |
| 长历史与本地压缩 | 用不同合成标记核对历史、system、tools、注入前缀和原文。假原生客户端只收到本轮核准内容，文本 16,000 字符可过，16,001 被拒。压缩前后核对空摘要、保留边界与本轮唯一调用。手动压缩、分支摘要、直接调用和预热均无 Dots 请求。 |
| 同会话切回 Qwen | 走 Qwen → Dots → Qwen 并恢复一次会话。核对同一 transcript 和分支上的模型变更、用户条目与 Dots 回复。Qwen 可引用仍在保留范围内的 Qwen 轮和 Dots 回复，正常工具及压缩可用。重试保持原请求键，续轮不另发。 |
| 开关、升级与独立运行 | 未知 schema、缺少绑定、停用或回退时禁止自动补投。验证原版 Orca 与 Pi 无补丁，插件在 Connector 未启动、无 OpenAI 配置的环境下可独立工作。移除插件后原模型功能正常，Orca 数据库无插件写入。 |
