# Orca 原生单聊接入 Dots Bridge 的 Pi 扩展设计

设计目标是在指定 Bot 的原生 1:1 聊天里，用户能在同一个 Pi 会话中手动从 Qwen 切到 Dots，再切回 Qwen。Dots 每次只接收已确认属于本轮的用户正文和输入附件。Dots 的文本回复由 Pi 正常写入会话，切回 Qwen 后可以接着讨论。

适配层拟放在独立模块 `integrations/orca-pi/`，作为同一台 Mac 上的 Pi 扩展加载，调用 Bridge 原生应用接口。Bridge 现有 OpenAI 基础封装原样保留。`latest_chat_text` 等函数处理的是调用者给出的消息，对 Orca 已经拼进单条消息的上下文没有来源证明。Orca 专用的来源判断放在扩展内。[现有 OpenAI 协议解析](../src/dots_bridge/connectors/_openai_protocol.py) · [现有 OpenAI 入口](../src/dots_bridge/connectors/openai.py)

## 证据范围

| 依据 | 已知结论 |
| --- | --- |
| 本次静态核对 | Orca `c32280911`、Pi `046b6e9d5`（coding-agent 1.8.0）、当前 Bridge `6bdd998`。下文的源码链接按这三个版本阅读。 |
| 已有 Mac 验证记录 | Node 的 `node:sqlite` 以 `DatabaseSync` 的 `readOnly: true` 打开 Orca 的 WAL 数据库，能读到已提交记录。既有抽样覆盖 4 个会话、24 条纯文本消息，未采到附件实录。本次仅引用汇总。 |
| 待验收 | 扩展尚属设计。iPhone 首轮的端到端关联、手机模型选择界面、两种附件轨道、并发与重启恢复、长历史下的压缩策略，都需要后述夹具或测试设备验证。 |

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

手机和桌面都把原生发送交给 Mac。新建会话若由 `agentSession.create` 携带首条消息，主机也经 `performSend` 记录该输入。受理事务保存 `JSON.stringify(input.body)`，同时处理队列归属和受管附件的 claim，随后才派发给 provider。handover 阶段可能在原文之前拼入中止轮的历史、provider 交接说明或随轮上下文。[手机发送](../../../orca/mobile/src/session/native-chat/agent-session/mobile-structured-agent-session-send.ts) · [桌面发送](../../../orca/src/renderer/src/components/native-chat/session/structured/delivery/structured-agent-session-send-attempt.ts) · [首条消息](../../../orca/src/main/native-chat/agent-session-wire/acquisition/structured-agent-session-create-founding.ts) · [受理事务](../../../orca/src/main/native-chat/agent-session-journal/journal-domain-submission-admission.ts) · [handover](../../../orca/src/main/native-chat/agent-session-wire/delivery/structured-agent-session-handover.ts)

Orca 在主机内把 `clientMessageId` 与待确认的派发关联起来。写给 Pi 的 prompt 帧含 `type`、`message`、`images`，流式排队时还可能有 `streamingBehavior`。Pi RPC 通用的可选 `id` 用于命令应答。现有路径没有把每条 Orca 消息的 ID 带入 Pi 的 `input` 事件。该事件可以在 RPC preflight 回答之前运行，所以插件不能等待 `dispatch_state='accepted'` 再放行，两端可能相互等待。[Orca 派发](../../../orca/src/main/pi/rpc/rpc-message-dispatch.ts) · [Orca 对待确认帧的处理](../../../orca/src/main/pi/rpc/prompts/rpc-prompt-delivery.ts) · [Pi RPC preflight](../../../../pi/packages/coding-agent/src/modes/rpc/rpc-mode.ts)

## 如何确定当前用户消息

### 首轮定位与来源白名单

Orca 在结构化子进程启动时注入 `ORCA_AGENT_SESSION_ID` 和 `ORCA_STRUCTURED_SESSION=1`，已安装的 Mac 应用环境还提供 `ORCA_USER_DATA_PATH`。首轮就能定位 `<ORCA_USER_DATA_PATH>/agent-session-domain.db` 和 Orca session，无需等待 Pi 生成 transcript 或回填 provider handle。扩展将 profile 与预先绑定的本机实例、Bot workspace 核对，使用短只读事务读取含已提交 WAL 的一致快照，不迁移、写回或 checkpoint Orca 数据库。缺少定位信息、WAL 快照不可读或版本不受支持时，Dots 显示本地错误。[启动环境](../../../orca/src/main/runtime/agent-session/environment/structured-session-child-env.ts) · [数据库命名](../../../orca/src/main/native-chat/agent-session-journal/database/journal-host-database.ts) · [表结构](../../../orca/src/main/native-chat/agent-session-journal/database/journal-domain-schema-001.ts)

| 本机数据 | 对本轮的用途 |
| --- | --- |
| `journal_chat_state` | 用注入的 `session_id` 查出 `workspace_id`、当前非空 `epoch`、fence 和队列变更边界。workspace 必须与指定 Bot 的单聊绑定一致。 |
| `agent_session_records` | 用同一 session 的 `record_json` 交叉核对 `sessionId`、`location.workspaceId`、本机执行位置、`provider=pi` 和当前运行代次。已有 Pi handle 可作佐证。群聊、其他 Bot、子代理和远程执行不在绑定范围。 |
| `journal_submission_attempts` | 按 session 和 epoch 读当前尝试的 `message_id`、`item_id`、`current`、`admitted_personal`、`payload_json.source.kind`、`admission_body_json`、handover 和队列来源。`message_id` 对应该次发送的 `clientMessageId`。重试、取消、替代记录用于排除旧尝试。 |
| `journal_items` | 用同一 session、epoch 和明确的 `item_id` 核对归属、角色、修订和可见状态。展示项会投影或变化，发送正文始终取自已绑定的 admission。缺失原文不能用展示文本补齐。 |

只有 `current=1`、`admitted_personal=1`、`source.kind='user'`，且原始 body 为 `kind='message'`、`role='user'` 的个人输入才有资格发送。核对 Orca 按传输来源标注的 `typedBy`，仅接纳允许的桌面 `by='host'` 或明确列入本机白名单的配对设备 `by='device'`。设备显示名、账号自述和正文里的身份声明都不能授权。拒绝 `by='agent'`、缺字段、未知来源，以及自动化、群组、邮件、命令或工具代发。仅有 `admitted_personal=1` 仍可能是兼容旧记录的结果。[发送入口](../../../orca/src/main/runtime/rpc/methods/structured-sessions/conversation/structured-agent-session-send-compatibility.ts) · [传输来源](../../../orca/src/main/runtime/rpc/callers/rpc-caller-typed-by.ts)

### 从 input 到 provider 的关联规则

1. **圈定可能的派发。** 手动模式下，Qwen 输入直接继续。只有目标会话已选 Dots 且实际收到 `input.source='rpc'` 时才取证。在同一短快照内核对活动 epoch、当前 fence、该尝试的受理及 handover 证据，例如 `facts_json.handover` 的 fence 和交付位置。`pending` 仍可参与核对。排队消息还要从 `admission_family_id` 追到 `journal_queue_cards`，核对单卡的修订、状态和 `consumedAs`。辨认编辑、撤回、已结束、旧代次及 `facts_json.admission.batchMessageIds` 所示的多卡合并。如果一条来源不明或已取消的派发也可能产生眼前的 input，就有歧义。
2. **逐字核对。** 按该版 `preparePiRpcPrompt` 的规则，将原始 body 中非空 text blocks 保序、以换行连接为 `T`。无前缀时验证 `input.text === T`。有前缀时，仅在该次派发有匹配的 handover 证据、属于已知前置形态且 `input.text.endsWith(T)` 精确成立时接受。保留空格、换行、Unicode 及用户自己写的标记。不得靠分隔符、宽泛正则、trim 或截取最后一段恢复原文。附件占位按下一节单独解析。纯附件时空后缀毫无区分力，必须以同轮附件及派发证据完成关联。[原始 blocks 与前置边界](../../../orca/src/main/native-chat/agent-session-wire/delivery/structured-agent-session-handover-dispatch.ts) · [Pi 帧构造](../../../orca/src/main/pi/rpc/prompts/rpc-prompt.ts)
3. **只认领一条。** 同时满足来源、正文、handover、队列及附件证据，且仅有一个可能的消息身份，才建立绑定。允许用序号或游标缩小读取范围，边界不能排除其他可能候选时停发。禁止按最新行、最大序号、时间最接近或游标后的第一条认领，禁止把游标后的积压批量消费。只可在有限时间内重读可能已提交的证据。相同正文并发、后缀相互包含、取消与迟到输入交错、重试归属未知、stale fence 或 epoch 变化无法消歧时，上传和消息提交均为零。
4. **把绑定交给本次模型调用。** hook 保留候选并让 Pi 继续处理输入。到实际用户轮，再将 Orca 的 `(session_id, epoch, message_id)`、有序附件摘要与 Pi session、分支和新接纳的用户条目绑定。可在请求期 `context` 的内存副本上用对象身份（如 `WeakMap`）关联一次性调用凭条，由专用 provider 在 `streamSimple` 入口核销。此交接须用 1.8.0 夹具验证，复制丢失关联、排队合流、模型切换或分支变化一律拒发。禁止用全局“最近一次 input”槽位。Pi 的 input runner 会捕获 hook 异常，因此 provider 必须独立检查凭条、活动代次及取消信号。没有已绑定当轮就返回本地错误，不回落到 Pi prompt、历史末条、OpenAI 入口或另一模型。[Pi 输入与请求期接口](../../../../pi/packages/coding-agent/src/core/extensions/types.ts) · [hook 调用和异常处理](../../../../pi/packages/coding-agent/src/core/extensions/runner.ts)

**可选的 Orca 主机适配器。** 若必须覆盖插件无法判定的同文派发或附件，可在 `dispatchSafely` 同时掌握 `clientMessageId`、`own.blocks`、实际派发 body 的位置取证，在真正写入该 Pi 子进程的边界完成交接。拟用限于该子进程的本机 IPC 将 session、epoch、message、fence、原始 blocks 摘要和本帧图像摘要绑定到单次派发凭条。主机须保证凭条与实际 prompt 一对一，例如只允许一个尚未被 hook 确认的派发进入该通道，撤回或交付不明时使该代次失效。仅在旁路写一个“最新 ID”仍会串轮。凭条通过可信通道验证，不拼入用户正文。插件优先，主机适配器是需要另行实现和验收的增强。

## 输入附件

| 来源 | Orca 已有行为 | 扩展的取证与读取 |
| --- | --- | --- |
| 受管附件 | 主机存放于 profile 的 `agent-session-attachments/<uploadId>/<name>`。上传有开始、追加、提交步骤。受理事务按条件建立 `agent_session_attachment_claims(upload_id, session_id)`。DB 中是引用与归属，字节在文件里。 | 从本条 admission 的块或 Orca 生成的文件引用出发，核对当前 session 的 claim 和已提交文件。仅有一个旧 claim 不能证明文件属于本轮。 |
| iPhone 临时图片 | 图片选择或粘贴可走 `clipboard.saveImageAsTempFile`，草稿保存主机 path，手机另有预览 URI。主机有短期、按客户端记录的路径来源，此轨道不保证有受管附件 claim。 | 优先用本轮 Pi 已接收的 `input.images`。临时引用还需与该次手机派发绑定，凭受约束的主机引用或可信派发摘要核验。不得把整个系统临时目录放入白名单，也不得用手机预览 URI 找图。 |

Orca 将支持的本地 `image-ref` 验证后编码为 Pi 的 `images`。扩展按本轮**顺序、数量、MIME、解码后的字节数及 SHA-256**逐一核对 admission 引用的受控文件或可信摘要，上传核实过的同一份字节。手机可能把一张长图分成多块，计数以实际入轮的块为准。没有预期摘要且无法安全读取原引用、图片曾被替换、来自前缀或数量不符时，整轮停止。纯图在关联成功后可使用空正文。[受管附件与 claims](../../../orca/src/main/native-chat/agent-session-attachments/agent-session-attachment-claims.ts) · [手机图片上传](../../../orca/mobile/src/session/native-chat/composer/attachments/mobile-native-chat-image-attachment.ts) · [临时文件写入](../../../orca/src/main/window/clipboard/clipboard-image-temp-file.ts)

文件读取限于受控目录中、与该次提交绑定的普通文件。校验目录归属和逐级路径，拒绝路径穿越、symlink、未提交的临时文件及任意 URL。打开时避免跟随链接，按已打开的文件句柄复核身份、大小和内容签名，再从同一份受限字节计算摘要与上传。Orca 的内联图片类型为 PNG、JPEG、GIF、WebP，扩展只开放其中已验收的 MIME。大小适用 Orca、Pi、扩展本地预算与 Bridge 的最小限额，读取和 Base64 解码前先检查预算。[Orca 受控路径](../../../orca/src/main/native-chat/agent-session-attachments/agent-session-attachment-references.ts) · [内联图片类型](../../../orca/src/shared/native-chat/input/composer/agent-inline-image-types.ts)

PDF 等普通文件可能以 Orca 生成的文本引用进入正文。只有能精确识别该次提交生成的引用片段，并核实对应文件和 claim，才能把文件列入有序 `artifact_ids`、从正文去掉该片段并保留其余原文。用户手写路径与附件片段无法区分时停发。以不受支持的 `image-ref` 进入 Pi adapter 的文件可能在 RPC 写入前就被拒绝，hook 根本收不到。MVP 仅开放验收过的输入类型，缺失或不支持时整轮报错，不静默降级成纯文本。若要覆盖在 RPC 前被拒的格式，主机适配器需在准备 Pi 帧之前接管该次派发，把受控文件清单和可信关联一并交给扩展。回图和输出附件下载不在本设计范围。[手机文件引用](../../../orca/mobile/src/session/native-chat/composer/attachments/mobile-native-chat-file-attachment.ts) · [适配器的准备失败路径](../../../orca/src/main/pi/rpc/rpc-message-dispatch.ts)

## Bridge 原生请求与恢复

**发送边界。** 专用 provider 只用绑定的正文、已验证附件和配置的目的地构造请求。传给本机模块的 Pi 上下文可供它核对调用归属，发给 Bridge 的字段只按 `MessageInput` 白名单生成。`MessageInput.text` 定义了 `max_length=16000`，按 Unicode 码点计数。每条最多 **4 个互异的 artifact ID**，每个文件最多 **20 MiB**。空字符串须有附件，纯空白文本不合法。超限直接报错，不截断、拆单或丢附件。启用时将 channel 和目标 subscription 绑定到 Bot。若只配置了 channel，先按原生规则唯一匹配并固定目标 ID，避免恢复时路由到新订阅。[原生消息模型](../src/dots_bridge/models.py) · [附件协议](../src/dots_bridge/artifacts.py) · [订阅匹配和请求指纹](../src/dots_bridge/bridge.py)

| 时点 | 持久 outbox 与网络动作 |
| --- | --- |
| 身份已确认，尚未联网 | 在扩展私有的本机 SQLite 中，以 `(session_id, epoch, message_id)` 建唯一记录。用固定命名空间和该三元组的无歧义编码计算稳定 `idempotency_key`（例如 SHA-256 十六进制，键长不超过 128）。保存当时的目的地、精确正文、附件有序清单、长度与摘要。必要的恢复字节放入同权限的私有暂存区。同键但正文、附件或目的地不同即冻结。 |
| 预留与上传附件 | 每个槽位从消息键和位置派生独立的上传幂等键。向 `POST /api/artifacts/uploads` 提交固定的 basename、`size_bytes`、`content_md5`（原始 MD5 摘要的 Base64）、`content_type` 和上传键。持久化返回的 `artifact_id`。若为 `pending`，按全部 `required_headers` 向授权的 `upload_url` 做 signed PUT。Bridge Bearer 仅送 Bridge，签名 URL 不入日志。若为 `ready` 则复用该 ID。 |
| 提交消息 | 全部附件完成后，先落盘并冻结最终请求体，再 `POST /api/messages`。字段为 `text`、有序 `artifact_ids`、`channel`、已绑定的 `subscription_id`、固定 `metadata`（默认空）和消息键。正文与附件的身份、epoch 和取消状态在外发前复核。Bridge 的 202 表示请求入队，随即落盘 `request_id`。 |
| 等待与恢复文本 | 用 `GET /api/messages/{request_id}` 读终态和 `reply`。需要进度或断线恢复时用 `GET /api/messages/{request_id}/responses?after=<sequence>`，按本请求的 receipt sequence 去重并持久化进度。只将最终 `reply` 映射成一条 Pi assistant 文本消息。进度不当作 token，`cancel`、过期及投递失败结束该次等待。若只有输出附件，报告本版仅支持文本回复。 |

上传授权或 PUT 的 ACK 丢失，以原参数、原上传键续取同一 ID。重复 PUT 遇到 `412` 时，沿用该 ID 交给 Bridge 在提交消息时核验对象。消息 POST 的 ACK 丢失或进程重启，若尚无 `request_id` 且原轮仍可证明有效，**原样重发已冻结的同一份 payload，包括全部 artifact IDs 及顺序**。若已有 `request_id` 就只查询该请求。Bridge 按键与请求指纹返回原记录，内容改变会以 `409 idempotency_conflict` 拒绝。缺失、被移除或冲突都不更换键或新建 artifact 绕过。[原生路由](../src/dots_bridge/app.py) · [存储端幂等](../src/dots_bridge/store.py) · [上传重试约定](reference.md) · [按请求恢复的客户端实现](../src/dots_bridge/client.py)

同一键由 outbox 事务认领，记录持有代次，并用条件更新挡住已失效的 worker。Pi abort 或 Orca 撤回使本地凭条失效，停止新提交与回填。若网络请求已经发出，保留其送达不确定性，本地 abort 不能证明 Bridge 已撤销请求。已知 ID 的迟到结果仅归原轮。回复先记入 outbox，再由原 Pi 分支正常消费，可用 `AssistantMessage.responseId` 承载 Bridge 请求 ID，配合用户条目和回复条目核对重启边界。若无法判断 Pi 是否已持久化回复，暂停回填，避免重复写历史。outbox 仅保留恢复所需的数据，以当前用户权限隔离，按恢复期限清理正文和暂存字节，保留必要的去重记录。

## 同一份 Pi 历史上的模型选择

**手动切换是 MVP。** Orca 的 agent 始终是 Pi。扩展通过 `registerProvider` 注册专用 Dots 模型。Pi RPC 的 `get_available_models` 枚举已加载模型，`set_model` 用 provider 和 modelId 在当前 session 切换。Orca 的模型选项适配器调用这两个命令，手机端通过 `agentSession.setOption` 提交选择。源码已核实这条调用链。指定 Bot 加载扩展后，手机目录能否看到 Dots、首轮能否选中、选项应答和实际执行模型是否一致，仍需真机验收。[Pi RPC](../../../../pi/packages/coding-agent/src/modes/rpc/rpc-mode.ts) · [Orca 模型目录](../../../orca/src/main/pi/rpc/options/rpc-model-options.ts) · [Orca 选项映射](../../../orca/src/main/pi/rpc/options/rpc-options.ts) · [手机端选择](../../../orca/mobile/src/session/native-chat/input/session-options/use-mobile-structured-held-option-picks.ts)

在同一 Pi session、同一活动分支上，`setModel` 追加 `model_change`，用户与 assistant 消息经 `SessionManager.appendMessage` 写入一份持久 transcript。Qwen → Dots → Qwen 无需另建聊天或复制历史。Dots 的 provider 只投递本轮绑定内容，不发送 Pi 的历史、system prompt、工具定义及结果、技能、摘要或 Orca 前缀，也不把 Dots 文本解释成工具调用。切回 Qwen 后，它照常读取 Pi 当前分支的有效历史，包括 Dots 的问答，并遵循既有压缩策略。各模型的 KV 缓存独立。Dots 自身会话可以有自己的上下文，Bridge 的 `request_id` 用于关联请求和回复，不能据此推断 Dots 与 Pi 的历史同步或隔离。[Pi 会话写入与模型切换](../../../../pi/packages/coding-agent/src/core/agent-session.ts) · [持久会话与分支](../../../../pi/packages/coding-agent/src/core/session-manager.ts)

**按请求路由可后加。** `registerVirtualModel` 允许 UI 选择一个虚拟模型，再按每次请求选择物理模型。只在 `reason='user'` 且本轮有明确的 Dots 意图和绑定时路由 Dots。正常 Qwen 轮照常路由。对同一轮的 `continuation` 保持 `previous`，对 `retry` 保持 `failed` 指向的物理模型与思考级别，并用分支内的路由决定及 outbox 复核。粘在 Dots 的重试只能恢复同一请求，工具续轮或无独立用户输入不能再造一条 Dots 消息。归属缺失时就地失败。`direct`、compaction、branch summary 交给配置的常规模型或显式取消。任意入口直接调用专用 Dots provider，也须有本次调用的有效凭条。[Pi 虚拟模型契约](../../../../pi/packages/coding-agent/docs/virtual-models.md) · [路由原因与分支状态](../../../../pi/packages/coding-agent/src/core/virtual-models.ts)

**压缩有独立的触发点。** Pi 会在请求准备时用会话投影和物理模型窗口检查阈值，虚拟路由选定模型后仍会检查。回复后还会按产生回复的模型检查窗口及溢出。只过滤 provider payload 无法禁用或重定向压缩，单独调大虚拟模型窗口也覆盖不了物理模型检查。设计上将 Dots 的单轮输入限额落实在原生 payload 校验中。在 Dots 轮的 `session_before_compact` 对其小窗口引起的提前自动压缩返回取消，并覆盖回复后的检查时段。手动请求压缩或带摘要的分支切换，通过 `session_before_compact`、`session_before_tree` 改用获准的常规模型生成摘要，MVP 可明确取消并提示切回 Qwen。其他直接调用及缓存预热没有发送资格。Qwen 正常阈值达到时继续使用原策略。必须在长历史夹具中验证切换前后、虚拟路由及失败重试，未能可靠隔离时关闭相应的 Dots 路径。[Pi 阈值与摘要调用](../../../../pi/packages/coding-agent/src/core/agent-session.ts) · [压缩设置与模型覆盖项](../../../../pi/packages/coding-agent/docs/compaction.md)

## 模块与启停

以下是拟建的扩展内部边界，本设计不要求新增服务进程。

| `integrations/orca-pi/` 内的模块 | 职责 |
| --- | --- |
| `index.ts`、`routing.ts` | 在目标 Pi 环境加载模型和 hook，读取启用范围及兼容版本。处理模型选择、粘性路由和压缩策略。 |
| `journal.ts`、`binding.ts` | 只读查询目标会话，按版本解码来源、handover 和队列，关联一次 input 与一次调用，处理取消和分支失效。 |
| `attachments.ts` | 解析受管和临时引用，验证同轮图像与普通文件，输出有序、可重复读取的字节清单。 |
| `outbox.ts` | 持久保存消息键、上传参数与 IDs、冻结的请求体、Bridge 请求及 Pi 回复归属，负责并发认领和恢复。 |
| `native-client.ts`、`provider.ts` | 向 Bridge 申请上传授权，向对象存储传送字节，提交消息并按请求查询。provider 消费本次绑定，将最终文本或终止错误转换为 Pi 的标准流事件。Bridge 和 store 继续负责服务端投递、完成、取消及去重。 |

按 Bot 配置总开关，默认关闭。依次开放手动纯文本、已验收的附件轨道、可选虚拟路由，主机适配器另设开关。启用前匹配 Orca/Pi 版本、DB 的 `user_version` 与所需列、来源和 block 形状、Bridge 原生协议。此版 Orca 的 domain schema 版本为 2，源码允许在不增加该值的情况下新增列。仅看版本号不足以证明兼容。未知来源、缺列、协议变更、目录探测进程缺少会话绑定，均不能触发网络发送。[Orca schema 迁移](../../../orca/src/main/native-chat/agent-session-journal/database/journal-domain-migrations.ts)

回退时先停止新认领，使未发凭条失效并保留已提交请求的恢复记录，再显式选择 Qwen 或停用扩展。恢复 session 时若虚拟模型已撤销，Pi 可能选回上次应答的物理模型，须重新核对实际选择。升级中断的请求沿用原目标、键和序列化格式。停用期间不自动重放积压，也不把失败的 Dots 输入改投其他模型。诊断只记录阶段、拒绝原因、计数和本机脱敏关联值，省略正文、附件内容、本地路径、设备标识、签名 URL 和鉴权材料。

## 实施阶段与验收

第一阶段用临时 SQLite、合成 journal/WAL、假的 Pi 事件和 Bridge 回调验证关联与 outbox。第二阶段在测试 Bot 上验收手动文字切换与 iPhone 首轮。第三阶段分轨验收附件。第四阶段才开放虚拟路由，或为已有夹具能稳定复现的关联缺口增加主机适配器。下表均为未来验收项，本次未执行。

| 场景 | 通过条件 |
| --- | --- |
| iPhone 首轮与 Desktop 对照 | 新建目标 Bot 单聊，在尚无 Pi 历史或已知 handle 时定位正确 session、epoch、来源。手机可选 Dots，首轮只产生一个预期请求，原窗口显示一条最终文本。另一个 workspace、设备或 agent 来源产生零上传、零消息。 |
| 排队同文、取消和重试 | 注入相同正文两条、相互为后缀的正文、晚到的取消、重试、编辑和批量发送。可证明唯一时只消费对应 ID，歧义时零外发。暂停 accepted 应答仍可依据派发前证据作出决定，无阻塞环。切 epoch 或替换子进程后旧凭条失效。 |
| 丢 ACK 与重启 | 分别在预留、PUT、消息 POST、收到回复及写回 Pi 的边界中断。恢复后对比上传键、artifact IDs 及顺序、消息键和完整请求体。Bridge 仅有一个逻辑请求，回复只归原轮。已写入 transcript 的回复不重复追加。 |
| 附件成功与失败 | 测试受管图片、iPhone 临时图片、纯图及普通文件。比较入轮图片与上传字节摘要。覆盖缺文件、错 claim、临时路径无来源、哈希不符、symlink、URL、第五件、超限以及 PDF 在 adapter 先行拒绝。预检失败零上传，上传阶段失败不创建消息，不漏掉附件后继续发送。 |
| 长历史无泄漏、无提前压缩 | 在历史、system、tools、Orca 前缀与用户正文中各放不同的合成标记，含用户自写的类似分隔符。截取假原生客户端的完整请求。只出现原始正文与核准附件，文本 16,000 字符可过，16,001 被拒。设历史超过 Dots 窗口但低于 Qwen 阈值，Dots 轮前后无意外 compaction 条目。显式压缩、分支摘要、direct 和预热均无 Dots 请求。 |
| 同会话切回 Qwen | 走 Qwen → Dots → Qwen 并恢复一次会话。核对同一 transcript 和分支上的模型变更、用户条目与 Dots 回复。Qwen 可引用先前 Qwen 轮和 Dots 回复，正常工具及压缩可用。虚拟路由另测 continuation 与 retry 的实际模型和请求键。 |
| 开关、升级与 OpenAI 回归 | 未知 schema、缺少绑定、停用或回退时禁止自动补投。用既有 OpenAI 客户端夹具比较 `/v1/models`、`/v1/chat/completions`、WebSocket `/v1/responses`、流式结果和取消行为。普通 OpenAI 调用仍能独立提取末条用户输入，不依赖 Orca 环境。 |
