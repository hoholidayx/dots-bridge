# OpenAI Connector 轮次与 Pi 压缩修复计划

2026-12-15 独立复核。基线为 `dce0b07` 加工作区 8 个未提交文件。下文 Bridge 路径及行号均指此次快照。Pi 指本机 `pi/pi` 的 `046b6e9d5`（1.8.0），Pi 核心相对路径从 `packages/coding-agent/src/core/` 起算。pi-dots 指相邻仓库 `pi/pi_extensions/pi-dots` 的工作区，含未提交 PI-0 改动。该快照已提交为 `f70756c`。第一至三节保留当时的证据，第四、五节为原计划。[第六节](#p1-progress)和[第七节](#p2-progress)记录后续实现和验收范围。

**上线状态（2026-12-15）**　0.7.5（`a259828`）已部署。P1、P2-1 和 P2-2 已完成，P2-3 按决定暂缓。共享入口拒绝已识别摘要，保持 pi-dots 本地处理方式。[上线核验及回退](../DEPLOYMENT.md#openai-connector)

## 一、逐条复核

| 原结论 | 判定 | 证据及影响范围 |
| --- | --- | --- |
| P1-1 续轮重复投递 | **成立** | `src/dots_bridge/connectors/_openai_protocol.py:97–128` 从尾部找 user，允许跳过后续项。`openai.py:451–453,524–536,838–859` 可据此上传旧图或重新入队。离线验证了 Chat 的 tool、assistant.tool_calls、普通 assistant 结尾，以及 WS 的 function_call_output 结尾。触发条件是请求仍包含旧 user 且通过选项校验。只有工具输出、没有任何 user 会被拒绝。WS 带非空 tools 也会在 209–215 行先报错。无键或换键有重复风险，HTTP 同键同载荷可由 Bridge 复用，见 `bridge.py:376–392,455–456`。不能据此认定远端必然重复执行。 |
| P1-2 摘要识别与空回复 | **部分成立，泄漏风险按 P1 修** | `_openai_protocol.py:451–492` 限定双消息、system/developer 精确文本和包装形状。`openai.py:134–135,433–450,530–531` 在普通 Chat 共享这条特例。短摘要漂移可外发，完全同形的普通请求也会被吞掉。**“≤300 KiB 都会发出”不成立**。漏判后还要过 `_openai_protocol.py:52–94` 的非空、16,000 码点和内容校验。普通纯文本超过 300 KiB 返回 413，含内联图时另有预算。空摘要确会影响有效上下文，且插件路径也主动采用了这个策略。它是当前设计的取舍，不能视作保留全部上下文。 |
| P2-1 错误码与解析开销 | **部分成立** | `openai.py:111–149,433–436` 把超过 300 KiB 的解析错误统一改报 413。对在适用预算内的坏 JSON 会掩盖 400，但已超硬上限时提前 413 合理。`_image_inputs.py:25,39–61` 在 Content-Length 和流式累计两处拦截超限，超上限请求不必读完。无图模式由 300 KiB 扩大到 4 MiB，未单设大包并发限制。开图模式的 28 MiB 解析在 HEAD 已存在，且 `openai.py:363,526` 有两槽信号量。资源增幅需压测，不能断言本次新增了全部开销。 |
| P2-2 存储副本与保留 | **部分成立** | `store.py:28–32,54–63` 与 `bridge.py:409–444` 保留请求、事件、元数据及回执，正文可能同时在多个字段出现。正常情况下不会复制未选中的历史，也不会把 SQLite 当成 Dot 的模型上下文重放。R2 保存已上传附件，不能据此推断 R2 静态加密配置。`docs/reference.md:400–406,420–424` 已写明单 owner、数据库未整体加密和 prune 的局限。`store.py:1003–1004,1055–1063` 的投递过期与删除分开。仓库有 `cli.py:95–100,157,221` 和 `scripts/vps-cleanup.py:13` 手工入口，未发现内置自动清理策略，无法凭仓库排除外部定时作业。 |
| P2-3 会话关联与隔离 | **部分成立** | `openai.py:395–409` 传固定路由和 connector、protocol、model，未传客户端会话键。`tests/test_openai_connector.py:187–225,504–544` 验证忽略 previous_response_id、固定路由。`bridge.py:409–424` 每个新请求有独立 request_id、eventId，回复可按请求关联。缺的是跨轮会话标识，不等于所有任务共用一个 ID，也没有证据断言 Dot 内部一定串话。 |
| P3 schema | **成立** | `docs/reference.md:403` 仍写 1–5 → 6。`store.py:159–175,257–263` 在事务中接受版本 1–7，最终写入 7。 |
| P3 版本 | **不成立，作为发布检查保留** | `pyproject.toml:7` 和 `src/dots_bridge/__init__.py:10` 均为 0.7.4，彼此一致。工作区存在未发布改动本身不构成版本错误。不能把本次新行为打成同名 0.7.4 制品或写成已上线。 |

另有一处兼容风险。原审查指出的 `tests/test_openai_connector.py:241–262` 确实以 user 收尾，但 `tests/test_openai_protocol.py:22–35,56–71` 明确允许 user 后接 developer、assistant。改为严格末项校验需要更新这些预期，并在发布说明列出行为变化。`docs/reference.md:47–51` 目前描述的是选择最后一条 user，仅凭重复的 user 结尾仍无法判断客户端是否有意再次发送。

## 二、离线证据与复现方法

使用项目虚拟环境执行 `.venv/bin/python -B -m pytest -q -p no:cacheprovider`，761 项通过。`.venv/bin/ruff check --no-cache src tests` 通过。以下是额外的内存探针，不属于这 761 项。使用 `tests/test_openai_connector.py:25–161` 的 MockTransport、ASGI 客户端和 FakeBridge，不接触正式 Dot、消息库或 R2。

| 输入或步骤 | 当前工作区实测 |
| --- | --- |
| Chat 先放 user=old，分别以 tool、带 tool_calls 的 assistant、普通 assistant 收尾 | 三个独立请求均 200，各向假上游提交一次 old |
| WS response.create 的 input 为旧 user 加 function_call_output | 空 tools 得到 response.completed 并提交旧正文一次。改为非空 tools 得到 error，无新增提交 |
| Pi 1.8 默认摘要请求，分别原样、system 末尾加一个空格、前置额外 developer 消息 | 原样 5/5 返回 200 且零提交。两种偏移各 5/5 返回 200 且各提交一次含合成历史的正文。偏移再加自拟 X-Dots-Purpose 也不改变现状 |
| 包装正确但 system 偏移，user 文本 16,034 码点 | 400，零提交。短正文同样偏移可被提交 |
| 精确摘要用尾部 JSON 空白补至 307,200、307,201、4,194,304、4,194,305 字节 | 开图及关图两组均依次为 200、200、200、413，全部零提交。相同预算的短正文偏移样本为 200、413、413、413，只有第一项被提交 |
| 未闭合左花括号加空白至上述四种长度 | 开图及关图两组均为 400、413、413、413。第二项虽在 4 MiB 以内，解析错误也被改写 |

**Pi 样本来源。** 在 Node 进程内禁用网络连接、替换 fetch，使用虚构模型 `openai-completions`、假密钥和单条合成 user。调用 Pi 构建产物的 `generateSummary`（首次、更新）、`compact`（拆轮包含历史及前缀两次调用）、`generateBranchSummary`，捕获序列化的 5 个 JSON 请求体，回放到上述 ASGI 客户端。未抓取真实会话或通过外部代理。给 Pi 返回空文本、正常 stop 的模拟 SSE 后，首次及更新结果均为空，拆轮仍有拼接标题，分支仍有前言。用 Pi 的 `buildContextEntries` 输入 a → b → 空摘要 c，保留点 b，结果仅为 c、b。以上验证了生成、匹配和投影，未运行完整 Orca 切模型流程。

## 三、压缩标识与阈值的取舍

**首选让 pi-dots 在本机处理已知的压缩事件。** 识别发生在有事件类型的地方，无需先把完整历史传给 Connector。若将来明确要远程处理，只对该次请求显式标识用途。大小限制独立执行。

| 方案 | 代码依据与结论 |
| --- | --- |
| 本地压缩 hook | Pi `extensions/types.ts:815–822,1541–1559` 提供触发原因、重试状态、取消或自定义结果，没有按次追加请求头的返回字段。`agent-session.ts:2941–2964,3015–3073,3343–3398,4255–4307` 显示接管成功会跳过默认摘要。pi-dots 工作区 `src/pi/routing.ts:176–208` 已对匹配路由返回空摘要并取消需要摘要的分支切换，`src/pi/provider.ts:27–31` 仍为 PI-0 不外发实现。不能把“新增 hook”列成从零开始的修复。需验证真实加载、模型匹配与异常路径。 |
| 专用 header | **可传递，单靠它不能可靠证明来源。** Pi `sdk.ts:340–357,412–424` 组装 transformHeaders，`packages/ai/src/models.ts:914–917` 应用它。`before_provider_headers` 事件只带 headers，`before_provider_request` 只带 payload（`extensions/types.ts:927–941`）。普通调用、摘要及其他直接请求无法仅靠这两个事件区分。全局“下一请求是压缩”的标志会被并发、取消、拆轮、预热或重试误用。模型静态 headers 也会标记普通聊天。 |
| metadata 或自定义 JSON 字段 | 若插件自建请求可以携带，但在解析请求体前无法据此选择读取预算。SDK、代理和兼容端可能丢弃或拒绝扩展字段。`openai.py:402–409` 不会把任意客户端 metadata 传给 Dot。Pi `compaction/compaction.ts:597–639` 直接调 streamFn 或 completeSimple，未设置普通循环的 onPayload。对照 `packages/agent/src/agent.ts:244–246,482` 和 `packages/ai/src/api/openai-completions.ts:288`，不能假设常规 payload hook 必然覆盖摘要。 |
| 按最大字符数识别 | **否决作为分类器。** 短摘要和正常聊天重叠。超长真实提问不能被当成压缩并返回假成功。16,000 是所选正文的 Unicode 码点上限，300 KiB、4 MiB、28 MiB 是序列化请求体的字节上限。中文、转义、历史及 Base64 都会改变比值。仅将这些限制用于校验、拒绝和资源控制。 |
| 无插件精确匹配 | 仅适合明确启用的旧版本兼容探测，不能用作隐私保证。格式相同的正常引用和真实摘要可能完全同形。格式变化可漏判。若要求保证零历史外发，应启用经验证的本地入口，或停用该 Pi 到通用 Connector 的路由。仅靠负向摘要标记，标记丢失后仍可能落入聊天。 |

**空回复需要单独决策。** Pi `compaction/compaction.ts:587–595,721–754,982–1047` 接受正常 stop 的空文本，并可能附加文件列表。`session-manager.ts:470–510` 按 firstKeptEntryId 投影，旧 JSONL 可保留，切回其他模型不会自动恢复旧前缀。pi-dots 的 `tests/compaction.integration.ts:8–72` 已断言这一取舍。建议保留当前明确选择的 Dots 本地截断模式并在启用时说明影响。需要保留前文语义的用户应取消本次压缩并提示切换至获准的常规模型处理，覆盖 overflow 不可无限重试。禁止静默把历史交给另一模型。分支摘要、拆轮和其他直接调用分别验证，不能把空回复当成无损操作。

## 四、修复顺序与接口设计

### P1-A 阻断非用户续轮

1. 修改 `src/dots_bridge/connectors/_openai_protocol.py` 的两个 latest 函数。Chat 数组末项必须是有效 user。WS 字符串输入维持原样，数组末项必须是 user 且 type 缺省或为 message。空项、非对象、工具输出、assistant、developer、无效 user 都不能向前搜索。允许历史里有工具结果且最终为有效 user，继续忽略 Chat 顶层工具声明。保留现有 WS 工具选项限制。
2. `openai.py` 经现有 ProtocolError 在上传、入队和 SSE 响应头之前返回 400，param 指向具体末项。WS 用现有 error 事件，保留连接和后续有效请求。不能给旧轮分配请求 ID。保持原生提交、取消、幂等和 FIFO 处理不变。严格校验不解决重复发送同一完整 user 的问题，重试仍须原键与原载荷。
3. 修改 `tests/test_openai_protocol.py`、`tests/test_openai_connector.py`、`tests/test_openai_images.py`、`docs/reference.md` 与 README。发布前通知依赖尾部占位消息的客户端移除占位，禁止自动把工具结果改写成 user。

### P1-B 隔离压缩路径

1. 在 pi-dots 的 `src/pi/routing.ts`、`src/pi/provider.ts` 和 `tests/compaction.integration.ts` 验证路由已注册、身份已核实的用户轮才可进入未来原生发送路径。压缩、分支摘要、无绑定的 direct 请求、预热都不能获得发送权限。检查 hook 未加载、抛错或被其他扩展替换时是否回到默认模型调用。未能保证时禁用对应 Dots 路由。不要改 Pi 核心。
2. 在 Bridge 的 `connectors/openai.py`、`_openai_protocol.py`、`cli.py`、`scripts/vps-openai-service.py` 区分通用模式和显式配置的 Pi 兼容模式。默认通用 Chat 不隐式吞掉同形请求，也不自动扩到 4 MiB。先完成 Pi 客户端迁移或隔离，再移除兜底。未经标识的通用 Chat 不承诺识别历史。部署脚本显式记录模式，诊断只记录模式、判定原因和计数。
3. 如需保留无插件旧格式兼容，将规则移到独立模块，例如 `connectors/_pi_compat.py`。仅在明确启用的专用实例接受已验证格式，先鉴权和校验参数，再按策略空回复或拒绝。对近似但不完整格式返回 400。若需要同时接受未标识的普通 Chat，文档必须标注残余漏判风险，不能称为严格模式。
4. **可选的受控协议**仅在确有远程调用需求时实施。让插件拥有实际请求构造点，在已鉴权的专用入口为每次调用设置 `X-Dots-Purpose: chat` 或 `compaction`。后者可只发最小控制载荷，无需发送历史。双方锁定版本和允许的载荷形状。缺失、重复、未知值或与内容冲突一律 400，禁止回落至通用路由。网关不得从不可信外部输入继承该标记。认证、调用者范围、用途和内容校验分开，测试代理剥离、伪造及普通聊天误标。该协议不是本地 hook 的前置要求。

### P2-A 限额与错误映射

- 在 `openai.py:_read_json` 与 `_image_inputs.py:bounded_body` 先按已鉴权入口选硬上限，校验 Content-Length 并逐块计数。普通无图 Chat 和 WS 保持 300 KiB，旧摘要兼容入口最多 4 MiB，开图 Chat 最多 28 MiB。相同入口需要检查 JSON 才能区分图片时保留外层大包上限，再判定内容预算。不能按请求自报的类型无条件扩大限额。
- 超过适用硬上限立即 413。硬上限内 JSON 损坏、非对象或参数类型错误保留 400。有效 JSON 经分类后超子预算返回 413。正文超过 16,000 码点仍用 400。避免统一重写 ProtocolError。保留 401/403 优先级与现有错误封装。
- 无图大包读取前设置独立并发预算，覆盖读入和解析直到释放缓冲区，限制排队与读超时，过载明确拒绝。开图路径先复用已有两槽限制，避免嵌套抢占。以分块、慢读、断线和并发压测确定容量。不得持有解析槽等待远端 Dot。

### P2-B 数据保留

**范围调整（2026-12-15）**　本轮只处理 P2-1 和 P2-2。P2-3 暂缓。现有单 owner、固定配置的 Dot 路由保持原样，不引入会话键或隔离承诺。

- 更新 `docs/reference.md`、`DEPLOYMENT.md` 及 Novia 运维仓库 `my_services/dots-bridge/README.md`。列清 SQLite、WAL、备份、R2 对象、代理日志各自存什么、谁可读、加密范围、保存期限、清理责任人与恢复窗口。先约定保留期限，再由运维预览 `cleanup --days`，核对在途、共享附件、授权期和待收件数据后按编号执行。审查 `maintenance.py`、`scripts/vps-cleanup.py`。不要把 prune、超时或 ACK 当成全量删除，不默认引入自动删除或定时服务。
- 原复核中的会话关联建议留作历史参考。可关联请求不代表能隔离 Dot 的远端上下文。

### P3 发布和回退

- 修正 `docs/reference.md:403`，用临时库验证 1–6 到 7、7 重启、未知版本拒绝及失败回滚。发布时统一 `pyproject.toml`、`src/dots_bridge/__init__.py`、锁文件、构建产物及部署记录，明确兼容开关和迁移顺序。此次修复无需为 Connector 新建数据库或迁移 schema。
- 先在隔离实例回放，再小范围启用。发现历史外发、旧轮入队、假成功或异常资源增长，先停受影响的客户端路由，保留已提交请求的查询及取消语义。按原请求 ID 核对，禁止自动重派。必要时回退上个已验证制品和配置，保留最新数据库。0.7.4 仍有旧轮风险且不拦截摘要，回退后继续禁用有风险的入口。

## 五、离线验收门槛

| 测试组 | 必须通过 |
| --- | --- |
| 轮次与副作用 | REST、SSE、WS 分别覆盖末项非 user、空项、非法项、旧图和工具输出。被拒请求的上传、POST、回执均为 0。合法末轮、纯图、工具声明和历史工具结果后一条新 user 正常。WS 报错后下一轮可用。重叠请求、原键重试、断线恢复、取消与推送隔离通过 |
| Pi 真实序列化 | 按第二节生成脱敏 fixture，放入 `tests/fixtures/pi-1.8/`，记录生成命令、Pi 版本和模型适配。测首次、更新、拆轮、分支、额外前缀、角色及部件变化、同形普通问答、标记丢失与冲突。严格路径不明来源零提交。兼容命中时按策略验证 REST、SSE stop、usage、[DONE]、无请求 ID、零上传、零 Dot 调用 |
| Pi 会话 | 用临时 JSONL 验证手动、threshold、overflow、切树、重启、并发与取消。对 Qwen → Dots → Qwen 比较磁盘原始记录、截断边界、实际模型输入。明确选择截断时只保留预期尾部，取消时无新增压缩条目。本地接管时抓取 HTTP 请求数必须为 0，真实正文标记不能进入日志 |
| 边界与负载 | 300 KiB、4 MiB、28 MiB 各测 −1、等值、+1，16,000 码点测同样边界。覆盖中文、转义、畸形 JSON、图片仅在历史、分块、无 Content-Length、中途断开及并发 1/2/4。记录 RSS、排队、线程与响应延迟。实际并行解析不超过配置，异常后槽位回收。结果按各入口预算验证 400/413，未授权大包不能进入 JSON 解析 |
| 存储与路由 | 临时 SQLite 与假回调、假对象存储验证迁移、清理预览、引用保护、消费游标及不同会话同幂等键。请求 ID 逐项归属，无跨会话错配。若无会话键扩展，保持旧 metadata 完全一致 |

实施后在隔离环境执行 README 的完整开发检查，包括 pytest、Ruff 检查与格式检查、构建，并核对 `uv lock --check`、安装后版本及启动选项。记录基线与新增用例差异。761 项通过是修复前的基线，各阶段须另行记录验收结果。

<a id="p1-progress"></a>

## 六、P1 实施记录（2026-12-15，离线）

**状态**　两个 P1 修复已提交为 `b2a8810`，随 0.7.5 部署。回退到 0.7.4 会重新出现旧轮重发与摘要外发风险。

### P1-A 只接纳以 user 收尾的新轮

[协议解析](../src/dots_bridge/connectors/_openai_protocol.py)只检查数组末项。Chat REST、SSE 非法末项返回 HTTP 400，错误参数指向末项或其字段。WS 数组末项还需 `type` 为 `message` 或缺省，拒绝后同连接可继续使用。失败在上传、提交和 SSE 开流前发生。WS 字符串、历史工具结果后接新 user、Chat 工具声明、用户前缀和有序图片维持原语义。相同完整 user 的重试仍需复用原幂等键。

### P1-B 将本地接管和兼容策略分开

- **pi-dots** 沿用现有 PI-0 路由、一次性绑定、`session_before_compact` 和 `session_before_tree`。未改插件、Pi、Orca 或目标 Bot 配置。PI-0 provider 仅核验和捕获，尚未实现原生投递。未实现可选远程用途协议。启用路由前必须核实本地 hook 生效，不能依赖 Connector 保证历史不离开客户端。
- **共享 Chat** 使用 `reject`。已识别摘要在预算内返回 400 `pi_compaction_disabled`。保留摘要特征的变体在两种模式下均拒绝，错误码为 `ambiguous_pi_summary`。超出入口硬上限时先返回 413。启用图片不提高摘要预算。服务端不根据客户端自报的 header、metadata 或字符数开启空回复。
- **专用 Chat** 可显式设置 `--pi-compaction empty`。仅[已验证的 Pi 1.8 格式](../src/dots_bridge/connectors/_pi_compat.py)可在 4 MiB 内本地完成，鉴权和参数校验照常执行。空摘要可能截断活动上下文，切换模型也不会自动还原。格式识别仍可能误判同形普通消息或漏过新格式，详见[接口约定](reference.md#pi-compaction)。

### 可复现实验和未覆盖范围

使用已构建的 `@earendil-works/pi-coding-agent` 1.8.0 目录复核样本。脚本禁用网络，使用合成文本和假凭据，日常 pytest 直接读取 JSON，无需 Node。

```sh
node tests/fixtures/pi-1.8/capture.mjs "$PI_CODING_AGENT_DIR_PATH" | cmp - tests/fixtures/pi-1.8/chat.json
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
uv lock --check
```

- 插件依赖和本机 Pi 构建产物生成的 5 个请求逐字节一致，拆轮的历史请求与首次摘要相同，故存 4 份。回放覆盖 REST/SSE、system 偏移、额外消息、去除 system、拆分部件、残缺包装、同形文本、认证、300 KiB 与 4 MiB 边界及普通中文提问 15,999 至 16,001 码点。另将 5 次实际 ASGI 空回复交回 Pi SDK 解析，均完成且模拟上游零请求。
- Bridge 全量 811 项通过，较基线增加 50 项。Ruff 检查、格式检查、锁文件校验、隔离构建和临时 uv 环境安装通过，核对了新模块与 CLI 选项。构建沿用源码版本号，仅供本机验证。
- pi-dots 工作区的类型检查、40 项单元测试和 14 项集成测试通过。离线覆盖本地手动及阈值压缩、普通模型路径、绑定失败和重载等场景。真实 Bot、目标网关、溢出重试和重启后的全链路验证仍需在启用前完成。
- 本次顺带保留硬上限内的 JSON 解析错误 400，并为大包读取和解析复用两槽限制。P2 的后续处理见下节。P3 发布核验见第八节。

<a id="p2-progress"></a>

## 七、P2 实施记录（2026-12-15，离线）

P2-1 和 P2-2 已提交为 `ffc9149`，随 0.7.5 部署。未改 pi-dots、原生消息路由、投递幂等、数据库 schema 或服务配置。未在生产环境预览或删除数据。

### P2-1 请求资源与错误码

- [输入预算](../src/dots_bridge/connectors/_openai_body.py)在校验 Bearer、Origin 与幂等头后，先检查声明长度，再逐块计数。普通 HTTP 文本和 WS 的 300 KiB、显式空摘要的 4 MiB、开图 Chat 和编辑的 28 MiB 保持原样。HTTP 读入总限 60 秒。400 表示硬上限内的解析或参数错误，413 表示字节预算超限。408 和入口 429 在上传、入队前结束。[接口说明](reference.md#request-limits-and-backpressure)
- 大包路由按实例限制输入。开图 Chat 与编辑、取图共用两个处理槽。无图的 Pi 兼容模式单独使用两个槽。每组再允许两个输入排队，最长一秒。普通 300 KiB 请求入口无需抢槽。大 JSON 在线程内解析和提取用户轮，返回时丢弃历史。重复取消时也要等 CPU 工作完成再归还槽位，避免解析任务超出限制。等待远端回复时不持槽。
- [回归测试](../tests/test_openai_body.py)覆盖声明长度与实收不符、超限前拒绝、无长度分块、中文与转义、28 MiB 前后一字节、历史有图、慢读、断线、排队上限、超时和重复取消。人工延迟解析时，两项可同时进入，另外两项等候。四个回复等待可重叠。Pi 1.8 的 5 次摘要 SSE 仍可离线解析，模拟上游零调用。

**容量抽查。** 本机 macOS、Python 3.12，每组新进程，使用测试 ASGI 客户端与模拟上游。每次以 64 KiB 分块，块间让出事件循环。4 MiB 组扩展 Pi 初次摘要的合成历史，28 MiB 组在旧 user 中放小 PNG 和填充文本，末项为短文本。队列时间从发起到首块被读取，表中线程数为参与解析的不同线程数。RSS 是含测试依赖的进程峰值。单次本机采样只验证输入预算，不代表 VPS 吞吐、解码大图或真实 R2 性能。

| 输入 | 并发 | 峰值 RSS（MiB） | 解析线程 | 最长等待读入（ms） | 最长响应（ms） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 4 MiB | 1 | 130.5 | 1 | 0.2 | 8.9 |
| 4 MiB | 2 | 136.4 | 2 | 0.2 | 13.6 |
| 4 MiB | 4 | 147.8 | 2 | 13.0 | 20.9 |
| 28 MiB | 1 | 212.5 | 1 | 0.2 | 34.3 |
| 28 MiB | 2 | 246.7 | 2 | 0.2 | 63.9 |
| 28 MiB | 4 | 261.1 | 2 | 60.8 | 117.7 |

### P2-2 保留与清理

- [维护逻辑](../src/dots_bridge/maintenance.py)按截止日期预览时增加 `pushes` 和 `unconfirmed_pushes`。无匹配消费游标、任一全局或同频道游标落后都提示待核对。计数与编号绑定，旧预览没有计数时不能当成零。不创建消费者、不推进 ACK，也不更改删除集合。人工核对其他回执后再决定是否执行。预览后有新进展时重新生成编号。
- 核对 [VPS 启动器](../scripts/vps-cleanup.py)复用服务账户、原有私有配置和 R2 出口，透传参数及退出码，无需改脚本。维护操作先在库中保留去重信息，按引用和上传授权保护附件，再分批删对象，失败时沿用原编号。`prune` 没有同等保护。通过临时库验证无消费者、多频道及全局游标、旧计划兼容、预览范围冻结和重试。
- [存储边界](reference.md#retention-and-recovery)、[运维与恢复](../DEPLOYMENT.md#清理云端记录)及 Novia 运维手册已同步。30 天为手动预览默认值。备份和日志的建议窗口须由所有者确认后单独实施，未增加 TTL、定时任务或清理授权。

**验收。** 全量 832 项通过，较 P1 增加 21 项。运维专项 123 项通过。Ruff、格式、`uv lock --check`、隔离构建及临时 uv 环境安装通过，实测安装包的空库清理预览包含两项计数。回退后先停用旧版本缺少保护的入口，保留数据库和未完成操作编号，旧版本不能依赖新计数。

## 八、0.7.5 发布核验（2026-12-15）

- [应用提交 `a259828`](https://github.com/hoholidayx/dots-bridge/commit/a2598289654401497a01acf0da7733abf1362eda) 同步项目版本、锁文件、安装示例及 schema 说明。补充 schema 6 升级、schema 7 重启和未知版本拒绝测试。结合已有旧库及失败回滚测试，Python 3.11、3.12、3.13 各通过 834 项。生产库本来就是 schema 7，升级前后完整性检查通过。
- VPS 用独立 uv 环境核对源码和已安装包，以服务账户运行模拟上游验收后切换。线上经 NAS 验证摘要拒绝、末项校验、同连接 WS 错误恢复和大包 400/413 区分。未向 Dot 发消息或写入 R2，未执行生产清理。详见[上线记录](../DEPLOYMENT.md#openai-connector)和[回退步骤](../DEPLOYMENT.md#备份与恢复)。
- P2-3 仍暂缓。pi-dots 继续独立开发，本次没有安装 Bot 插件。未知格式的摘要仍可能进入普通聊天，要求历史不离开客户端时须核实本地 hook。
