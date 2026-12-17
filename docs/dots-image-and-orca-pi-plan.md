# Dots 接入规划 · Orca 的 Pi 插件与 OpenAI 兼容图片接口

> **PI-6 单收件箱**见 [PI-6 · Bridge Dot 单收件箱](pi-6-messages.md)。下文保留早期设计与当时的验收记录，当前已实现协议见[接口参考](reference.md)。

**API-1、API-2、API-3 已从 0.7.3 起在 [VPS](../DEPLOYMENT.md#openai-connector) 启用并通过[验收](#api-acceptance)。通用 CLI 默认关闭图片开关。0.7.5 已上线末项校验、摘要保护和请求限额。独立 Pi 插件已完成 PI-0 本地核验，尚未接入真实消息。** 最终接入 Orca 的交付物是一个可安装、可停用的 Pi 扩展。Orca 桌面端、手机端、主机进程和 Pi 核心均保持原样。

| 工作 | 入口与交付物 | 独立验收环境 |
| --- | --- | --- |
| [Pi 插件](orca-pi-integration.md) | 在指定 Bot 的原生单聊中手动切换 Dots，或保留当前模型并明确委托 Dot 异步处理任务。插件直连 Bridge，分别处理对话、任务回执和主动推送 | 关闭 Dots 的 OpenAI Connector，检查插件只走 Bridge 原生接口，其他模型保持原配置 |
| [OpenAI 兼容图片接口](#api-images) | 通用客户端通过 Connector 的 Chat 发图，通过 Images 生成或编辑图片 | 无需安装 Pi 或 Orca，不读取 Orca 数据库，使用官方 SDK 独立验收 |

**共同基础是已有的 Dots Bridge。** 两项工作都沿用原生消息、附件和回执协议。插件不需要 OpenAI SDK、Connector 进程、图片模型别名或图片 API 路由。停用任意一项不影响另一项。现状见[协议参考](reference.md)，图像输出与推送细节见[专项设计](dots-image-output-and-push.md)。

```text
Orca 原生单聊 → Pi 扩展（对话或异步派单）→ Bridge /api/* → Dot
通用客户端 → OpenAI Connector /v1/* → Bridge /api/* → Dot
```

- 插件只在本机读取 Orca 已提交的原始受理记录，结合 Pi 事件唯一定位本轮。匹配不明则提示并停止，禁止退回到已注入的 prompt、最近一条消息或另一接口。
- 两端可共享协议样本和验收用例，分别实现自己的输入解析与展示。服务端投递、完成、取消和幂等仍归 Bridge 与 store。一次用户操作只走一个入口。
- Dot 保有自身上下文，`request_id` 只关联请求与回执。目标 Bot 绑定到指定 channel 和 subscription。若要求模型记忆隔离，分别配置并验证独立的 Dot 目标。
- 不开发 Responses，包括 HTTP、SSE 和 WebSocket 扩展。已有 WebSocket 只做 Connector 回归。Bridge 原生的 `/api/messages/{request_id}/responses` 是按请求读取回执的接口，插件可以照常使用。

## 交付计划

编号仅表示各自内部顺序。PI-0 可以立即开展。两个项目均不以对方的任何里程碑为前置条件。

| 里程碑 | 内容与完成条件 |
| --- | --- |
| PI-0 · 只读验证 | 在未修改的 Orca 中加载插件。用合成数据和测试单聊验证 journal → Pi input → provider 的唯一关联。只捕获出站候选，不向 Dot 投递 |
| PI-1 · 最小可用插件 | 手动 Qwen → Dots → Qwen。只发本人本轮原文，原分支只写一次回答，验证重试、断线和取消。无需配置 R2 即可单独发布纯文本 |
| PI-2 · 图片输入 | 按受管图片、手机临时图片分别核验来源。走 Bridge 原生上传，缺少证据的来源保持关闭 |
| PI-3 · 回复图片 | 从原生最终回执下载附件，使用 Mac 绝对路径 Markdown 在一条回答内展示，失败时保留编号 |
| PI-4 · 主动推送 | 仅用 `/dots bind` 和 `/dots unbind` 管理唯一收件单聊。离线保留绑定，确认删除后释放，重新绑定只汇总积压 |
| PI-5 · [异步派单](orca-pi-integration.md#async-delegation) | Novia 保持当前模型，用户点名后用 `dots_delegate` 交办，返回任务编号。用 `dots_result` 查进度和结果。验证原会话通知、重启恢复、重复提交和跨会话隔离 |
| API-1 · Chat 看图 ✅ | 支持纯图、图文和多图。普通及流式请求均由测试 Dot 验证可读取原图 |
| API-2 · Images 生成 ✅ | 绘图客户端可从原请求的回复中取得单张 PNG，成功响应不含说明文字 |
| API-3 · Images 编辑 ✅ | 支持有序参考图，验证输入输出隔离和幂等重试 |

## Pi 插件适配 Orca 本轮消息

**模型切换入口。** PI-5 的派单授权和任务回执独立于模型切换，见[异步派单](#异步派单)。本节先说明对话模式，详见 [Pi 插件实施方案](orca-pi-integration.md)。模型由 CC Switch 管理，使用标准 `openai-completions`。独立扩展 `pi-dots` 计划通过 `registerProvider` 为指定 Dots Provider 挂接调用处理，按 Bot 开关启用。首版仅支持同一台 Mac 上指定 Bot 的原生个人单聊，手动选择模型。保留 Pi 当前会话和分支，不修改 Orca 受理记录。

### 裁切规则

裁切只作用于发给 Dot 的副本。Pi 原始历史继续保存，切回 Qwen 后可以引用 Dots 的回答。Dot 只接收能证明属于当前个人输入的内容。

| 输入成分 | 发送规则 |
| --- | --- |
| 本轮用户文字 | 取已绑定的 `admission_body_json` 中的原始文本块，按 Orca 规则保序连接，保留空格、换行、Unicode 和用户手写标记 |
| 本轮用户图片 | 只取核实归属的图片，顺序、MIME、大小和 SHA-256 逐一对应，按[原生附件协议](reference.md#attachments-and-final-sends)上传。纯图允许空正文 |
| Orca handover、历史补全、中止轮前缀、运行环境、Pi 指令、历史、摘要、工具及结果 | 全部排除，不让其占用本轮正文额度。禁止通过分隔符或正则猜测边界 |
| 上轮图片、前缀图片、未经核实的文件、群聊、自动化、工具续轮 | 无发送资格。若与本轮内容混合且无法辨清，整轮停止 |
| 超长或缺失 | 按码点计数，16,001 个码点报错。超过附件预算、缺图或有不支持的附件时整轮提示，禁止只发部分内容 |

例如，Pi 收到的 prompt 为“交接说明 + 上一轮终止记录 + 用户原文”，而本轮受理记录只有“比较这两张图”和两张图。核实唯一关联后，Bridge 只收到这句原文和两个按序排列的附件 ID。若用户自己输入“交接说明”几个字，原样保留。

### 实施顺序

1. **先用夹具验证来源。** 按[现有取证设计](orca-pi-integration.md#如何确定当前用户消息)复核实际 Orca、Pi 版本及 schema。在对话模式下，用户选中 Dots 且收到 RPC 用户输入时，依据主机环境定位目标 session、workspace 和 profile，以短只读快照核对当前 epoch、fence、个人来源、设备白名单、受理记录和队列修订。禁止按最新一行或最近时间匹配。
2. **绑定一次输入与一次模型调用。** Pi input 事件缺少可信 Orca 消息 ID。无前缀时逐字匹配，有前缀时必须同时有本次 handover 证据和精确后缀匹配。不能等待可能依赖 hook 返回的 accepted 应答。仅在候选唯一时，把 `(session_id, epoch, message_id)`、图片摘要、Pi 分支和用户条目绑定到本次 provider 调用，调用时再核验。歧义、换分支、撤回或凭条缺失均零外发。仅在插件内部收紧候选范围，不能可靠识别的场景标记为暂不支持。
3. **先通纯文本切换，再分轨开放图片。** 先验收桌面和 iPhone 首轮。受管图片核对当轮引用、session claim 与受控文件。手机临时图片用本轮 `input.images` 与插件可验证的当轮受控引用核验，禁止扫描临时目录、跟随链接或读取预览 URI。长图切片按实际块计数。纯图不能靠空文本后缀匹配。对缺少证据的轨道保持关闭。
4. **恢复同一请求。** 为防止上传或投递成功而本地未收到应答导致重复发送，采用[原设计的本地 outbox](orca-pi-integration.md#bridge-原生请求与恢复)。按三元组唯一认领，持久化目标、键、有序附件清单、冻结载荷和请求 ID。提交前再次核验身份和取消状态。未知送达时仅在原轮仍有效时原样重试，已知 ID 时按请求恢复。Pi abort 后停止提交和回填，不为模拟取消创建替代请求。
5. **只回填一条最终回答。** 进度可用于界面提示，不写入 assistant 历史。最终文本按原请求、原 Pi 分支只追加一次。超时、取消、过期明确提示。插件下载核实过的图片并保存到 Mac 稳定目录，按序把绝对路径 Markdown 图片嵌入同一条 assistant 正文，纯图也适用。预览失败时保留可恢复的附件编号。重启后先查 transcript，无法确认是否已写入时暂停自动回填。迟到结果不能写入新轮。
6. **保护原模型行为。** 切回 Qwen 后保留有效上下文、工具和正常压缩。Dots 的压缩在 Pi 本地返回空摘要，旧记录留在 JSONL，切换后仍沿用截断边界。禁止将 Dots 单轮 16,000 字符上限直接当作 Pi 整个上下文窗口。验证调用前后自动压缩、显式摘要、分支切换、重试和预热，不让其触发 Dots 外发。无法隔离的入口保持关闭。

### 插件验收门槛

- [ ] 合成 journal/WAL、假 Pi 事件及假 Bridge 回调覆盖同文并发、相互包含的后缀、编辑、撤回、合并队列、重试、旧 epoch、分支切换及缺失字段。无法唯一定位时，上传与消息计数均为零。
- [ ] 给历史、前缀、工具、原文及各张图片分别植入可识别的测试标记。检查出站正文、metadata 和上传字节，只有本轮原文及核准图片可见。用户手写的相似标记完整保留。
- [ ] 桌面、iPhone 分别验证新建单聊首轮、后续文字、受管图、临时图、纯图、多图和长图切片。覆盖缺 claim、错图、路径越界、文件被替换和不支持文件。记录各轨道是否可启用。
- [ ] 在预留、PUT、消息提交、收到回复和写回 Pi 的边界模拟断线、重启和取消。核对一个逻辑请求、一个原分支回复，未提交的旧凭条失效。
- [ ] 手动走完 Qwen → Dots → Qwen，恢复会话并检查长历史。原模型仍可读取截断点后保留的 Dots 问答，其他 Bot、后台任务、压缩和预热产生零 Dots 请求。

### 回复图片与主动推送

- [ ] 按[回图与收件箱设计](dots-image-output-and-push.md)将原请求图片与独立 push 分流。桌面和手机分别验证普通回答的 Markdown 图片。主动推送另测系统行，手机无法渲染时仅显示文字和编号。
- [ ] 按[单会话绑定规则](dots-image-output-and-push.md#41-单会话绑定)验证并发绑定互斥、重复执行与解绑。沿用专用消费游标，先持久化再 ACK。验证离线、重启、并发、取消和目标会话变更，防止重复显示、误投和反向触发模型。
- [ ] 按[失效绑定判定](dots-image-output-and-push.md#binding-lifecycle)测试正常关闭、崩溃、无进程时删除、旧目标缺失与再次绑定。核对 Orca 持久删除标记，超时只能使轮询租约失效。没有可靠证据时暂停，禁止自动换绑。
- [ ] 首次绑定从新消息开始，原会话离线恢复后补收。未绑定时 VPS 保存，重新绑定只汇总同一授权范围内的积压。运维先提供历史查询、附件查看与清理预览命令，再考虑面板。不自动转发到 GPT 或邮箱。

### 异步派单

旧 Orca Dots 工作台与 Novia 的配套 Pi 扩展、Skill 已于 2026-12-15 移除。PI-5 在同一个新 Pi 插件内独立开关，复用原生客户端与通知逻辑，不恢复侧栏、常驻 worker、旧本地数据库或 Unix socket。无需启用推送或切换模型。

- [ ] 例如用户说“交给 Dots 调研，完成后告诉我”，Novia 取得任务编号后能继续处理其他消息。只有用户明确委托的内容可以外发，禁止把同一轮同时作为 Dots 对话与任务发送。
- [ ] 按任务对应的 `request_id` 恢复进度与结果。验收同一会话多任务乱序完成、切换会话、离线补查和通知去重。关闭推送时仍可查任务，主动消息不能完成任务。

<a id="api-images"></a>

## OpenAI 兼容图片接口

本节只适用于通用客户端。在现有 Connector 内实现，保持模型别名 `dots` 与 Bearer 鉴权。普通文件和远程取图不在本轮。

自 0.7.4 起，Chat REST 与 SSE 忽略客户端工具声明、工具选择和历史工具结果，既不执行工具也不返回工具调用。自 0.7.5 起，线上要求数组末项是 user，拒绝工具续轮和助手占位，避免重复投递旧文字或旧图。若 Orca 已把交接说明写入这一条 user，Connector 会保留整条。原文核验和真实用户轮绑定仍由 Pi 插件在本机完成。[部署验证与回退](../DEPLOYMENT.md#openai-connector)

### 实现边界

| 代码 | 已实现的行为 |
| --- | --- |
| [协议解析](../src/dots_bridge/connectors/_openai_protocol.py) | 只取数组末项且要求其为 user，WS 也接受字符串。开启 Chat 图片输入时额外收集按序排列的图片块，WebSocket 仍只解析文本 |
| [Connector](../src/dots_bridge/connectors/openai.py) | 三个开关独立控制。先鉴权，按路由限制读取量。使用同一消息提交入口，按请求 ID 取回结果 |
| [图片校验](../src/dots_bridge/connectors/_image_inputs.py) | 校验 data URL、multipart 文件、图片参数与预算。通过整批预检后才上传 |
| [图片传输](../src/dots_bridge/connectors/_image_storage.py) | 通过[异步客户端](../src/dots_bridge/client.py)获取授权，用独立传输层访问签名 R2 地址，按原请求的最终回复筛选和验证单张 PNG |
| [消息模型](../src/dots_bridge/models.py)、[附件服务](../src/dots_bridge/artifacts.py)、[Bridge](../src/dots_bridge/bridge.py)、[存储](../src/dots_bridge/store.py) | 沿用既有纯附件、顺序、签名、幂等、投递与取消逻辑，无新增请求表或投递队列 |

上线前检查私有 R2 配置、上传和下载授权、对象保留策略，以及目标 Dot 是否能使用 `get_artifact_download` 并读取下载的图片。上传成功、Webhook 接收成功均不足以证明 Dot 能看图。

### 客户端契约

按 [Chat Completions 官方请求格式](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) 支持 `image_url` 内容块。开启 `--chat-images` 后可用。示例使用本地合成测试图，客户端负责读文件。

```python
import base64
import os
from pathlib import Path
from uuid import uuid4

from openai import OpenAI

image = base64.b64encode(Path("fixture.png").read_bytes()).decode("ascii")
key = str(uuid4())  # 同一逻辑请求重试时复用
with OpenAI(
    base_url="http://127.0.0.1:8766/v1",
    api_key=os.environ["DOTS_BRIDGE_API_KEY"],
    timeout=660,
    max_retries=0,
) as client:
    result = client.chat.completions.create(
        model="dots",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "图中左上角的数字是多少？"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}},
                ],
            }
        ],
        extra_headers={"Idempotency-Key": key},
    )
    print(result.choices[0].message.content)
```

1. 要求 `messages` 末项为 `role=user` 并且只解析此项的输入。忽略历史图文、system、developer、assistant 和工具结果，不下载或上传旧图。末条无效时直接报错，禁止退回上一条。整个 HTTP 包仍受请求体上限约束。
2. 保留字符串和文本块输入。图文数组按原顺序以换行连接文本块，图片按出现顺序编号。纯图传 `text=""`，不自动补提示词。空内容、只有空白文本、未知块或破损图片均拒绝。混排时 Bridge 分开存正文和附件，无法完整保留图文相对位置，建议正文明确写“第 1 张、第 2 张”。
3. 首版支持 PNG、JPEG、静态 WebP 的 Base64 data URL。拒绝远程 HTTP(S)、本地路径、SVG、动画、格式伪装及非法 Base64。可接受 `detail` 的常见值 `auto/low/high`，只作为兼容字段，不承诺改变 Dot 的视觉精度。不得按调用方路径读文件。
4. 普通请求只返回最终文本。流式请求沿用 Chat SSE 的 `dots_bridge.kind` 区分进度、最终回答和取消，正常结束发送 `[DONE]`。进度仍按整条消息送达。输出附件仍按[原生附件协议](reference.md#attachments-and-final-sends)用请求 ID 查询。纯附件回复须明确告知无可显示文字及取回方式，禁止伪造识图结果。

### 容量与校验

**Bridge 现有限额**为正文 16,000 个 Unicode 码点、每条最多 4 个互异的附件 ID、单件最多 20 MiB。有附件必带消息幂等键。超限时整轮拒绝，不截断、不拆成多次提问。

**首版预算**为 Chat 图片及编辑请求解码后总计 20 MiB、HTTP 包体 28 MiB、单图最多 2,500 万像素。20 MiB 原图经 Base64 编码约为 26.67 MiB，其余空间留给 JSON 和文本。四张图共用预算。部署时按[实测](#api-acceptance)预留内存，并对齐代理限额。普通纯文本仍按 300 KiB 验收，共享 Chat 默认拒绝已识别的 Pi 1.8 摘要，仅显式开启 [`--pi-compaction empty`](reference.md#pi-compaction) 的专用实例为此类请求保留 4 MiB，WebSocket 的 300 KiB 上限保持原样。

- 仅对开启图片能力的 Chat 和编辑路由放宽读入上限。校验 Content-Length，并按实际分块累计字节，在超限时停止读取。`_read_json` 和 `_parse_json` 共享路由预算，保留全局 `MAX_REQUEST_BYTES`。
- 解码前先核算各块长度及总预算，限制并发大请求。严格解码，核对声明 MIME、文件签名、尺寸、帧数和可解码性。图片校验放在受限工作线程，防止阻塞事件循环。上传校验过的同一份原始字节，不重编码。
- 所有块预检通过后才申请第一份授权。临时文件限定当前用户访问，失败或结束时清理。日志仅保留请求关联值、错误码、数量、大小和耗时，禁止写入正文、图片、路径、签名 URL 或凭据。

### 上传、重试与结果

1. 先完成鉴权、参数校验、整轮预检。客户端提供 `Idempotency-Key` 时沿用 Connector 的命名空间和哈希规则。未提供时，为带图调用生成一次随机消息键。该键仅能保护本次内部重试，跨 HTTP 请求去重需要调用方复用同一键。不能仅按图片内容去重用户的独立提问。
2. 每张图按消息键和槽位派生稳定上传键。固定 basename、MIME、字节数和原始 MD5 摘要的 Base64，调用 `POST /api/artifacts/uploads`。文件名采用图片 SHA-256 和类型后缀，不使用客户端路径。相同图片在不同位置仍有独立槽位。
3. 对 `pending` 携全部 `required_headers` 向签名地址 PUT 原始字节，不转发 Bearer、不跟随重定向。授权过期用原参数和原键重取。`ready` 复用原 ID。丢失 PUT 应答后重试得到 412，保留原 ID 交由 Bridge 在提交时核验。
4. 所有图片就绪后只提交一次逻辑消息。将精确正文、按槽位排序的 `artifact_ids`、固定目的地、metadata 和消息键交给 `send_message`。重试保持相同载荷。已知 `request_id` 后只读原请求。遇到冲突不得换键重投。
5. Dot 依次申请附件下载授权并查看图片，缺失或无法读取时明确报告。回复沿用 `report_progress` 和 `send_to_app(kind="reply")`。联调时检查 Dot 侧操作指引，确保纯图也能触发处理。

| 情况 | 预期处理 |
| --- | --- |
| 鉴权失败、格式不支持、容量超限 | 分别返回 401、400、413，指出有问题的字段或图片序号，零上传、零投递 |
| 存储未配置、签名上传失败 | 保留 `artifacts_disabled` 等稳定错误码，按 Connector 的上游错误规则返回，零消息。已上传的孤立对象按保留策略清理 |
| 同键改图、调序或改文 | 409，原请求不受影响。不得静默复用原结果或覆盖对象 |
| 等待超时、断线、被新请求替代 | 非流式超时返回 504，流已开始时走既有 SSE 错误或取消事件。保留 `X-Dots-Request-ID` 和禁止自动重试的错误头语义。断线只停止本地等待，不保证停止 Dot |

### Chat 输入图片验收门槛

- [x] 临时 SQLite、假对象存储和假回调覆盖纯文本、纯图、图文、多图、重复图及历史含图。逐项比对 Dot 收到的字节摘要、顺序、正文和投递次数。
- [x] 测试第 5 张、总量越界、像素越界、错误 MIME、损坏内容、远程地址、分块超限、未配置 R2 和第 2 张上传失败，验证没有残缺消息。
- [x] 模拟授权过期、PUT 丢应答、消息 POST 丢应答、同键并发、同键改内容、断线重连和旧请求被替代。每个逻辑请求最多入队一次，回复和取消不会串到其他请求。
- [x] 用官方 SDK 跑 `stream=False/True`，验证纯文本回归及图片能力关闭时的旧行为。独立验证 WebSocket、推送和消费游标不变。
- [x] 在用户授权的正式 Dot 上用无敏感内容的合成图验收。图中放随机数字，正文、文件名及元数据不含答案。交换两图顺序再问，核对答案次序。未通过前仅标记“附件链路已通”。
- [x] 更新 README、协议参考和客户端示例，写清支持格式、大小、纯图、进度、重试与失败取回方式。记录实测峰值内存及支持的并发数。

### 独立的图片输出接口

新增 `POST /v1/images/generations` 和 `POST /v1/images/edits`，复用同一个 Connector。使用 `dots-image` 别名，首版只接收单张 PNG 结果。只在 Images 成功响应中滤除文字。Chat、Pi 和主动推送保留各自的文本语义。按[回图方案](dots-image-output-and-push.md)分别验收生成和编辑，未验证的能力保持关闭。

<a id="api-acceptance"></a>

### 2026-12-15 · API-1 至 API-3 验收记录

**上线后复验**　Mac 从 NAS HTTPS 入口经 Tailscale 访问 VPS 的 Connector 与 Bridge 0.7.3（应用提交 `4aeca65`）。官方 Python SDK 通过 `/v1/models` 发现 `dots` 和 `dots-image`。下列 3 个正式请求均完成，每个请求只投递一次。生成和编辑用原幂等键及载荷重试，复用原请求 ID，返回的 PNG 字节完全一致。复验时确认 Connector 经 VPS 的 Mihomo 访问 R2。

| 项目 | 上线后实测 |
| --- | --- |
| API-1 · Chat SSE | 读出合成图片中的五位数字 `46637`，收到 3 个流式块，正常结束 |
| API-2 · Images 生成 | 用代码绘制白底绿色圆形，得到 1 张 256 × 256 PNG |
| API-3 · Images 编辑 | 输出 1 张 620 × 280 PNG，去除四周新增的 10 像素蓝边后，原图区域逐像素一致 |

**上线前联调**　使用官方 Python SDK 3.69.1 调用本机进程内的新版 Connector，按用户授权连接现有正式 Bridge、默认订阅的 Dot 与私有 R2。共 6 个逻辑请求，均完成且各投递一次。对前四个请求（双图 REST、SSE、五角星生成、拼图编辑）用原键和载荷重试，均复用原请求 ID，生成与编辑返回相同的 PNG 字节。两轮测试消息与附件均按正式环境策略保留。

| 项目 | 测试方法 | 结果 |
| --- | --- | --- |
| API-1 · Chat REST | 两张合成数字图按序发送，问题和元数据不提供答案。同键重试复查 | 正确返回 `17295,40040`，重试沿用原请求 |
| API-1 · Chat SSE | 交换两图顺序再问 | 正确返回 `40040,17295`，收到终止块 |
| API-1 · 纯图 | 只发一张新数字图，不附加文本 | 实际正文为空，附件一张。Dot 确认收到并询问处理意图，没有主动识别数字。若希望识图，请附上问题 |
| API-2 · Images 生成 | 要求浅蓝底、橙圆、白色五角星 | 单张 512 × 512 PNG，3,914 字节。解码后核对图案，成功响应无说明文字 |
| API-2 · 普通提示词 | 仅要求用代码画一张白底蓝色实心方块 PNG，未指定上传工具或回传步骤 | 单张 256 × 256 PNG，1,330 字节，图案符合要求 |
| API-3 · Images 编辑 | 两张参考图按输入顺序左右拼接，加绿色边框 | 单张 1156 × 276 PNG，14,176 字节。两块 560 × 240 区域分别与对应输入逐像素一致 |

五角星生成和拼图编辑提示词明确要求将一张新 PNG 作为原请求的附件回复，允许代码绘图。验收覆盖目标 Dot 的实际任务处理和图片传输，未指定或验证底层生图模型。Connector 原样发送 prompt。换用其他 Dot 前需按[仓库指引](../.agents/skills/dots-bridge/SKILL.md)核对它能否根据协议元数据完成任务。

**本地回归**使用临时 SQLite、假 Webhook 和模拟对象存储。[图片专项测试](../tests/test_openai_images.py)覆盖非法参数、无效附件、按序上传、鉴权、超限、同键并发与冲突、PUT 和 POST 丢应答、断开恢复、取消、超时、回复与推送隔离。新增[图文混合与缺图错误](dots-image-output-and-push.md#22-一次请求怎样变成一张图片)、MPO 多图容器拒绝、编辑文件 MIME 参数与历史图片标记检查。0.7.3 在 Python 3.11、3.12、3.13 下各通过 741 项测试，包含原有的纯文本、WebSocket、推送和游标用例。Ruff 检查、格式检查、锁文件核对、源码包与 wheel 构建通过。用构建后的 wheel 检查了健康端点、模型列表和图片路由鉴权。

**内存抽测**使用独立的本机 Python 3.12 进程，进程内 ASGI 客户端共享同一请求体，上传授权模拟为 `ready`。每请求两张 2048 × 1664 未压缩 PNG，合计 20,457,240 字节，JSON 请求体 27,276,507 字节。并发 1、2、4 个请求均完成，进程峰值 RSS 分别约为 252、368、342 MiB。每个 Connector 实例同时处理最多 2 个图片准备或结果读取操作，其余排队。等待 Dot 回复期间释放名额。抽测包含客户端内存，未涵盖代理、真实网络传输和最坏像素组合，不能作为生产内存上限。

启用方式见 [README](../README.md#optional-images)。[客户端示例](../examples/openai_images.py)支持纯图、图文、SSE、生图和编辑。[协议参考](reference.md#image-requests)列出选项、错误码和按原请求恢复的步骤。

## 发布与回退

插件与 Connector 图片能力分别配置，默认关闭。插件按 Bot 分别开放纯文本、图片来源、回复预览、主动收件箱和异步派单。Connector 单独开放 Chat 图片输入、Images 生成和编辑。各自记录版本、实测限制和未覆盖设备。

回退 Connector 图片能力时停止接收新的图片调用，保留原有文本和已提交请求的查询。回退 Pi 时先停止新认领，保留恢复所需的私有记录并切回原模型。停用期间不重放积压，不把失败输入改投其他模型。清理临时字节和过期记录时遵循现有保留策略。

开发检查遵循 [README](../README.md#development)。自动测试使用临时 SQLite、模拟对象存储与假回调。真实 Dot、R2 和设备联调单列验收，不能以单元测试通过替代。
