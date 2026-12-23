# Codex Dot TUI Hook 与 Pi 多后端调度

2026-12-22 · H1 验证交互式 TUI 的快照，H2 增加来源和视图生命周期，H3a-1 增加只读前台房间查询，H3a-2 增加单独启用的纯文字发送，H3a-3 支持引用回复，控制 v2 只返回官方入队 ID。H3b 按需取图、H3c-1 单图和 H3c-2 多图已通过回环及真实主房间验收。独立 Dot Adapter 已完成 [N4a 至 N4c 和 A1](codex-dot-delivery-plan.md#单段验收记录)，[A2a 进程内文字调用](#server-的-openai-兼容入口)已通过离线验收和真实主房间抽测。A2b 本机 HTTP 已通过 SDK、实验 TUI 回环和真实主房间验收。[A3a 图片生成](codex-dot-delivery-plan.md#a3-图片接口迁移) 已通过回环和真实主房间抽测。A3b 图片编辑和临时文件交接已通过回环及真实主房间抽测。单图与双图可按预览重绘，精确保色未通过。[S1 至 S4](codex-dot-delivery-plan.md#s1-至-s4-常驻-server) 已通过离线验收，S3a、S3b 和 S4 均完成真实主房间抽测。[N4d-1 固定入口与 N4d-2 原文发送](#模型入口与接管)已通过 Pi RPC 离线验收。N4d-3 已完成真实桌面单聊的绑定与文字回信验收，N4d-4 已通过桌面图文与模拟手机路径验收，手机真机另验。N4d-5 单聊联调已通过。N4e 已用两个独立 Pi 进程通过回环验收。

**用户在 TUI 正常打开 Dot，Hook 从官方业务处理后的房间状态取得结构化消息。** 独立进程指单独启动的自编译 TUI。无需额外启动 Dot 客户端，也不读取终端画面。现有 ChatGPT、Orca 和系统 Codex 保持原入口。

## 首选方案与备选路线

**首选 A，直接在自编译 TUI 挂钩。** 下图为 H2 已验证的输出路径。[分段交付计划](codex-dot-delivery-plan.md)把消息观测、来源识别、发送和 Pi 接纳分别验收。后文的一轮对话描述最终目标。

```text
用户操作 /dot、/agents
        ↕
自编译 TUI 的官方 Dot 业务处理 ←→ 官方同步、发送与房间
        ↓ 处理完成后读取前台已展示的状态
可选 Hook → 本机 Unix socket → 接收端（后续由 Server 持有）
                                 └┄ Plugin 调度器 → Orca 适配器 → Pi 主历史
```

**备选 B，Orca 原生 Chat。** 保留下文的协议研究，当前不切换 Orca 的 Codex Provider，不替换 ChatGPT 内置 CLI。B 绕开 Pi 调度，无法直接获得 A 的共享上下文能力。

### 一轮对话如何流转

1. CC Switch 配置统一入口 `pi-dots`。例如在同一 Pi 分支先用模型 A 制定计划，下一轮由 Plugin 内部调度到 Dot。Orca 始终看到同一入口。Plugin 内的 Orca 适配器只取本轮受理原文和选定图片，用户输入在 Pi 中保留一次。
2. **Orca 入口走 Dot 默认异步。** Server 收到 TUI 的入队回执后，Plugin 展示“已入队”并结束本轮。此时用户可以继续输入，无需等待本人回显、Dot 回答或下载完成。
3. Dot 先回文字、再单发图片。Plugin 从已绑定的事件流分别接纳两条来信。图片下载完成只更新原附件。下一轮若调度到模型 B，可按预算使用已接纳的结果。迟到消息留给后续轮次，不重跑 B。

### 范围和隔离边界

- 个人本机使用，不改 Orca 和 Pi 核心。需要终端，事件与控制通道分别连接指定的本机监听端，远端通信由 Codex 负责。
- **所有入口共用一个 Dot、一个主房间和一份远端上下文。** 不按客户端、Pi 分支或任务隔离消息。例如在 ChatGPT 里说过的话，可能影响随后从 Orca 发起的请求。Pi 只发送选定的本轮输入，Dot 仍可使用房间里已有的历史。
- 本机为托管 TUI 单独配置进程、Home 和缓存。标准 API 按请求匹配回复，`/dots bind` 只指定一个接收异步来信的 Pi 会话分支。切换模型保留绑定，换绑只改变本地投递目标，不切换远端房间，也不回放整段历史。
- 房间停放、后台同步、已读、输入心跳和预览由官方 TUI 决定。Hook 不额外订阅或翻页。只有调用方选定文件后才按 ID 下载。主历史保留接纳的对话，不批量复制远端历史，不自动代答。

## 已验证的能力

### 2026-12-21 · WorkSSD 自编译基线

`codex-dot` 分支基于 `f3db171`，Rust 1.99.1，未改源码的开发版报告 `codex-cli 0.0.0`。下列实测走原版 TUI，与 Hook、Pi 的验收分开记录。

| 项目 | 实测结果与设计影响 |
| --- | --- |
| 进程与账号 | 本机 App Server 握手返回独立 Home。复制同一账号凭据后可打开真实房间。尚未验证长时间并行刷新 |
| 房间 | `/dot` 打开主 Dot，`/agents` 当时仅列出一个 Dot。按 Dot 选择，由官方解析个人房间或共享 Dot 的 DM |
| 文字 | 3 次提交至回复可见为 4.80、4.03、2.91 秒，平均 3.91 秒。平均发送确认为 1.79 秒。小样本用于区分事件，不设为超时阈值 |
| 图文 | 图片提交后 4.57 秒确认、12.98 秒收到文字、13.72 秒另收图片。重新打开时两张预览显示正确的颜色。此处记录早期预览，后续取图见 H3b |
| 普通附件 | 21.31 秒出现 TXT 附件标签。粘贴本地 TXT 路径只得到文本，没有发送。普通文件上传与内容下载都不作为已支持能力 |

### 真实房间旁路观察

2026-12-21 H1 实机验证与原版基线分时复用 WorkSSD 的 `runtime/home` 和 `runtime/cache`。只验证了与系统目录隔离，未验证两版间的凭据、数据库、日志和缓存隔离或同时在线。以终端提交到 Hook 首次观察为准，短文本回复耗时 7.120 秒，带图请求的文字与纯图回复分别为 11.512 和 32.692 秒，引用回复为 11.188 秒。每项一次。官方预览中可核对图片色块交换，Hook 本身仅提供附件引用。真实房间的完整时序和复现步骤见 Codex 仓库 `docs/dot-hook.md`。

H1 观察到三个影响后续接入的行为。进入消息导航时会补入旧历史。关闭再打开同一房间时代次会改变，消息 ID 可以全部重复。切回编程界面再返回时，如内容不变，可能没有新快照。未来适配器需要明确区分视图生命周期和消息更新，再决定哪些内容可以写入 Pi。

### 2026-12-21 · H3a-3 控制 v2 真实主房间

Codex `8719b94` 用 WorkSSD 的既有实验 Home 分时运行，前台房间与控制查询一致。普通文字和引用第一条 Dot 回信各测一次。自控制端发送起，入队用时 0.002 和 0.004 秒，本人回显用时 1.314 和 1.381 秒，收到 Dot 回信用时 7.438 和 3.461 秒。两次的官方请求 ID 分别匹配本人消息。停放后房间查询为空。

发送前已有 `working`，首条 Dot 回信未引用本人消息，第二条则直接引用对应提交。测试依靠唯一标记核对两次回信。Pi 适配时，活动状态和时间先后不足以确定回复归属，缺少引用的推送仍按独立来信处理。完整时序见 Codex 仓库 [真实主房间记录](https://github.com/hoholidayx/codex/blob/8719b94cdfdd7b592439fb38b1fc3498a812f8c5/docs/dot-hook.md)。

### 2026-12-20 · 随包 CLI 离线对照

基线为本机 `codex-cli 0.179.0-alpha.5.1`，`codex features list` 显示 `tui_dots` 处于开发中，默认关闭。临时启用方式为 `codex --enable tui_dots`，进入本机交互界面后使用 `/dot`。打开房间可能触发已读上报。

使用原版 CLI、隔离的临时用户目录、模拟登录、回环 HTTP 和 WebSocket 服务进行验证。测试没有访问真实 Dot 房间。

| 检查 | 结果 | 对设计的影响 |
| --- | --- | --- |
| 终端渲染 | 100、52、31 列均能识别 5 条样例的发送者和消息边界。31 列仅首条保留时间，14 列连发送者也会省略 | 终端解析仅作对照测试 |
| 双向消息 | 8 条消息均能识别发送者和可见正文。不同 ID 的同文消息保持两条，同一推送重放只显示一次 | 按消息身份去重，禁止按正文去重 |
| 引用与附件 | 连续引用回复和独立推送可以显示成同样的行，附件可见文件名。样例的终端字节流中未找到引用字段、文件 ID 和发送请求 ID | 在渲染前取值 |
| 导出 | Dot 房间拒绝 `/export`，本次 `CODEX_TUI_RECORD_SESSION` 日志没有测试正文，含实验字段的 App Server 协议也未找到 Dot 房间方法 | 为本机客户端定义独立的方法，避免依赖日志 |
| 已读与输入 | 模拟服务收到了已读上报及输入心跳 | 后台同步不能冒充用户查看或输入 |

官方源码中，[Dot 房间](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app/dots/mod.rs)与普通 Codex 编程线程独立。房间消息不会产生 App Server 的编程轮次。`thread/read` 可用于解析消息关联的编程任务，不能据此读取 Dot 房间聊天。

## 与 ChatGPT、Orca 和其他 Codex 客户端共存

### 本机观察与隔离实测

2026-12-20 在这台 Mac 上，终端的 `codex`、ChatGPT 桌面端及 Spot、Orca 的三个 App Server 进程均使用 ChatGPT 内置的 `0.179.0-alpha.5.1`。通过进程树和 `lsof` 观察到多个进程打开了 `~/.codex/logs_2.sqlite`，三个 Orca 进程还打开了 `~/.codex/state_5.sqlite`。这些是当时的运行情况，不能据此推断其他版本可以安全共用数据库。

**已通过的离线测试。** 在禁止外网访问的环境中，用同一个原版可执行文件同时启动两个 `codex app-server --listen stdio://` 进程，分别指定两个空的临时 [`CODEX_HOME`](https://developers.openai.com/codex/config-advanced/)，将 `features.tui_dots` 分别设为 `true` 和 `false`，凭据存储设为 `file`。两端均完成 `initialize`、`initialized`、`config/read`，返回各自的目录和配置。检查两进程打开的 SQLite 文件时，状态、日志、记忆、目标和队列数据库均位于各自目录内。两个目录均未创建共享 daemon 控制套接字。关闭标准输入后，两进程均以退出码 0 结束，临时目录已移除。

该测试只验证了两个原版进程的本机隔离。未使用真实账号，未测试修改版、跨版本升级、凭据刷新或同一 Dot 房间的多端订阅。

### 自编译与 ChatGPT 内置 CLI 的替换评估

**可独立编译，优先并行安装。** [对应版本构建说明](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/docs/install.md)列出了 Rust 工具链和 `cargo build` 流程。2026-12-20 的对照版本来自随包 CLI，次日的独立构建使用 WorkSSD 上的源码分支。桌面端替换已搁置。

2026-12-20 只读核对 ChatGPT `26.1215.41732`。包内 `Contents/Resources/codex-cli/codex-package.json` 标明 `aarch64-apple-darwin`，入口 `bin/codex` 转到 `CodexCLI.app/Contents/MacOS/codex`。进程树显示 ChatGPT 直接启动了 `exec-server`，Spot 启动了 `app-server --listen stdio://`，两者当时均使用内置文件。

| 范围 | 结论与验证边界 |
| --- | --- |
| 终端或 pi-dots | 可用绝对路径选择个人版，单独设置子进程的 `CODEX_HOME`。改变 shell 的 PATH 不能证明桌面应用也已切换 |
| 桌面端的部分启动路径 | 随包 `Contents/Resources/app.asar` 的本地启动逻辑先检查 `hostConfig.codex_cli_command`，也会读取 `CODEX_CLI_PATH`，可解析外部文件路径并优先于内置候选。属于该版本静态观察。尚未验证实际启动时变量能否传入、是否覆盖主应用和 Spot，或是否有稳定的公开配置入口 |
| 覆盖安装包中的文件 | 不采用。主应用和内置 CLI 均由 OpenAI 签名，主应用 `codesign --verify` 当前通过。`Contents/_CodeSignature/CodeResources` 同时列出入口脚本和实际二进制。换成不同内容会破坏[原签名的资源完整性](https://developer.apple.com/library/archive/technotes/tn2206/_index.html)，应用升级也可能覆盖改动 |

即使切换成功，桌面端仍调用自己的服务协议。仅在 TUI 增加输出不会让 `exec-server` 或 `app-server` 自动提供 Dot 事件，也不会让 ChatGPT 界面自动消费旁路快照。

**可选验证，独立于路线 A。** 在独立 macOS 测试账号中记录原版进程树和启动参数，再仅对一次冷启动设置 `CODEX_CLI_PATH` 指向未修改的自编译基线。逐个核对主应用、Spot 及其子进程实际可执行文件、服务模式和数据目录。分别检查启动、普通会话恢复、工具审批、辅助程序和退出。未变化的进程单独记录。退出测试实例，去掉变量冷启动，确认恢复内置路径。保留原应用签名和日常账号配置。

### 路线 A 的隔离方案

以 `/Volumes/WorkSSD/projects/codex/` 为根，分别维护对照环境与独立进程。

| 用途 | 路径 | 状态 |
| --- | --- | --- |
| 官方客户端 | ChatGPT 内置 CLI、`~/.codex/` | 原样保留，不改全局 PATH、Provider、登录或更新方式 |
| 个人源码 | `codex/` | 已浅克隆，分支 `codex-dot` |
| 原版基线 | `runtime/bin/codex-dot` → `runtime/bin/codex-dev`、`runtime/home/` | 已存在。启动脚本设置独立 Home，保留交互式 `/dot` 作为对照 |
| 构建 | `runtime/env.sh`、`runtime/{cargo,rustup,target,cache,venv}/` | 已存在，构建时使用 |
| 自编译 TUI | H1 为 `runtime/bin/codex-dot-hook`，H2 为 `runtime/bin/codex-dot-hook-h2`，H3a-1 为 `runtime/bin/codex-dot-hook-h3a1`，H3a-2 为 `runtime/bin/codex-dot-hook-h3a2`，H3a-3 精简版为 `runtime/bin/codex-dot-hook-h3a3-v2`，H3b 为 `runtime/bin/codex-dot-hook-h3b`，H3c-1 为 `runtime/bin/codex-dot-hook-h3c1`，H3c-2 为 `runtime/bin/codex-dot-hook-h3c2` | 单独的 CLI 二进制。用显式的独立 Home、缓存、`--no-daemon` 和一次性 socket。模拟验收使用空临时目录与合成登录 |

基线曾按用户指示复制一次登录文件，未验证凭据刷新互不影响。实验端不链接或反写基线凭据。实际运行前检查 Home、数据库、日志、缓存和 daemon 连接。回退时关闭实验 TUI，恢复原启动入口。

## 路线 A · 业务事件 Hook

### 最小改动

以 Codex `f3db171` 为原版。H1 在 `codex-rs/tui/src/app/dots/mod.rs` 添加 Unix 模块、状态字段和观察点。H2 在 `App::handle_dot` 消费事件前识别来源，处理后从官方房间取状态。另在 `park_dot` 及同目录 `account.rs` 的关闭、停用、身份重置位置通知观察器。快照只从正常处理尾部发布，生命周期钩子独立生效。实现放在同目录 `hook.rs`。H3a-1 只在该 Hook 内复用展示与失活通知，控制协议放在 `hook_control.rs`。相对 H2 未增加官方源码挂点。

H3a-2 在 `tui/src/dot/mod.rs` 增加 Unix 专用的 `HookSend` 事件和不含正文的调试名称，在 `app/dots/mod.rs` 增加该事件的派发分支，向原观察点传入官方事件发送器。H3a-3 精简版给该事件加上可选的 `reply_to`，删去独立确认通道和 `hook_send.rs`。外部引用使用 `Room::reply_parent` 查找主列表或已载入回复线程中的目标，入队前调用 `Room::can_send_reply`，避免无效目标写入 TUI 的重试草稿。其余新增行为留在 Hook 下。H3a 阶段未修改 `RoomSync`、历史合并、`sending.rs`、远端传输、输入框、CLI、App Server、Cargo 依赖或终端绘制。

H3b 沿用前台房间通知。`hook_control.rs` 通过当前房间的官方 Client 取图。在 `tui/src/dot/upload.rs` 中抽出文件获取步骤，官方预览继续使用原解码和缩放流程。没有新增 TUI 事件或修改 H2 输出格式。

H3c-1 复用 `HookSend`，改为传入由官方 `create_initial_user_message` 构造的草稿。官方输入框的 `images::caption` 会移除图片占位并裁掉首尾空白。控制端传入的是原文，因此仅在 `app/dots/sending.rs` 把图注处理后的原入队逻辑抽成 `enqueue_dot_message`，TUI 仍按原方式处理图注。两条入口共用官方上传、排队、确认与草稿恢复。没有增加挂点、上传进度事件或关联表。

原先 N1–N2 的 `dot-native` 另行维护握手、房间、订阅与恢复。一次漏推会出现官方 TUI 已按 `after=m1` 补齐 m2，而独立视图只收到 m3 的分歧。已撤去这条路径和专用协议，旧测试记录可从 Codex 旧提交查阅。今后的缺口、重连、回执和预览决策都留在官方实现中。

### 启用与输出

接收方先在当前用户私有目录监听 Unix stream socket。仅为实验 TUI 设置绝对路径 `CODEX_DOT_HOOK_SOCKET`。保持官方 `tui_dots` 开关，手动模式由用户打开房间。托管模式由受管进程按下文开房。首次前台房间进入 `Presented` 后才尝试连接。未配置及相对路径关闭输出。接收失败或断开时不重试，不影响交互。重启实验 TUI 可重新连接。避免在全局 shell 环境或 Orca Provider 中设置该变量。

H2 每行一个 UTF-8 JSON 对象，共有字段为 `version=2`、`event`、`sequence`、`generation`、`origin`。仅识别 H1 的接收端应继续使用 H1。

`dot.snapshot` 包含 Dot、房间和视图代次，当前活动、输入和已读状态，以及按官方顺序排列的已载入消息。仅取前台房间，沿用 `Room::is_visible`，排除本地占位、其他参与者和已删除内容。消息含稳定 ID、本人或 Dot、时间、正文、回复关系及文件 ID、名称与 MIME 提示。H3b 从控制通道返回选定文件的本地路径，快照字段不变。字段及复现见 Codex 仓库 `docs/dot-hook.md`。

### H2 接收规则

- 每条连接独立计序。新连接、首帧、代次变化、序号不连续、`open` 或 `resume` 均先建立基线。序号衡量观察器生成的帧，无法检测上游缺漏。每次绑定还需独立的本地标识，不能仅凭房间 ID 恢复旧绑定。
- 仅当 `origin.source=push` 时读取 `origin.push_ids`。它只列本次普通推送中此前不在房间缓存、处理后可见的 Dot 消息。仍可能存在延迟或缓存以外的重放。按稳定 ID 去重，归属不明只展示。本人回显、编辑、历史翻页、HTTP 补齐和订阅握手中的回放均不直接当作新回复。
- `disconnected` 表示远端连接断开，房间仍在。观察 `subscribed` 与后续快照，重新核对缺口。`dot.inactive` 不含正文，按代次处理 `parked`、`closed`、`disabled` 或 `login_changed`。撤权通过官方关闭路径体现。身份清除后需重新启动实验 TUI 才能再次启用输出。本地读到 EOF 只表示旁路终止，不能推断房间已关闭。

### 解释边界

- 一个快照描述当次可见集合，包括已载入的旧消息和翻页内容。它不能单独证明某条消息刚刚到达、属于本次派单或已经被人阅读。接收方在内存中按房间、代次和消息 ID 对照。首帧只建基线，不能把整个快照追加给 Pi。
- 只保留最新待发快照，接收端慢时中间状态可能合并。某条消息消失可能来自窗口变化、换房或重新同步。闭合事件本身也可能被更新的帧覆盖。不能以单次缺行判断删除，或以活动状态判断一轮结束。
- 每个快照包含已载入的可见正文。接收端只在本次交互中使用，测试不记录真实内容。事件通道不接收指令，不提供文件字节、原始请求或登录数据。TUI 原有的已读、输入心跳等行为照常发生。

## H3 双通道决策

用户选择在官方 TUI 业务层增加输入 Hook。保留现有的 `CODEX_DOT_HOOK_SOCKET` 单向 JSONL v2 事件流。新增 `CODEX_DOT_CONTROL_SOCKET` 双向 JSONL v2，按请求 ID 逐条响应。两条通道均由本机接收方先在私有目录监听不同的绝对路径，实验 TUI 主动连接。可单独启用，路径相同时只保留事件输出。控制异常、慢读或断开不改变事件连接和官方操作。控制通道仅在 TUI 初始化 Dot 状态时尝试一次，不做持久队列或后台服务。

```text
pi-dots 独立适配器
  ├─ events.sock  ◀── H2 快照、附件 ID、生命周期
  └─ control.sock ⇄ 控制 v2
       ├─ room.current   → 前台房间与代次
       ├─ message.send   → 文字或有序图片，可附引用 → 官方发送队列 → 入队 ID
       ├─ message.send.paste → 临时图片 → 官方 PastedImages → 同一发送队列
       └─ image.download → 官方文件接口 → 临时路径
```

### H3a 控制协议

控制协议 v2 使用 UTF-8 JSONL。每条请求只回一行。握手拒绝 v1，旧客户端不会误等第二条发送响应。事件协议仍为 H2 v2。两条连接之间没有顺序保证。

```jsonl
{"id":"1","method":"initialize","version":2}
{"id":"1","result":{"version":2,"capabilities":["room.current","message.send","message.send.reply_to","message.send.image"]}}
{"id":"2","method":"room.current"}
{"id":"2","result":{"room":{"dot_id":"dot","room_id":"room","generation":"1e61e9ea-9e7c-4ee0-be9b-3bba6fb49be8"}}}
{"id":"3","method":"message.send","room_id":"room","generation":"1e61e9ea-9e7c-4ee0-be9b-3bba6fb49be8","text":"第一行\n第二行"}
{"id":"3","result":{"request_id":"0ecb53b9-dfc5-49b1-aad9-be29d66dfe11"}}
{"id":"4","method":"message.send","room_id":"room","generation":"1e61e9ea-9e7c-4ee0-be9b-3bba6fb49be8","text":"回复这一条","reply_to":"m7"}
{"id":"4","result":{"request_id":"2aa69de5-a14e-443d-9fdd-65b0e35a2c1a"}}
```

- 默认只有 `room.current`。未开房、停放和关闭时返回 `room: null`。发送需单次设置 `CODEX_DOT_ALLOW_SEND=1`。原样带回前台房间和代次，引用可选，只传直接父消息 ID。请求、响应和事件均按换行分隔，Hook 不设固定行长上限。控制端读到完整一行后派发，断开时丢弃未结束的半行。单次写入阻塞超过 5 秒结束对应连接。
- `id` 仅匹配请求与响应。重复使用会派发新命令。发送成功响应的 `request_id` 表示官方入队标识。失败后重发同文并引用同一目标时，官方可能沿用原 ID。调用方按本地调用区分轮次，不能假定每次都有新 ID。调用方在同一房间和代次的 H2 快照中按 `author=self` 和 `request_id` 匹配本人回显，取消息 `id`。Dot 的 `reply_to` 可以指向该消息。非本人消息的 `request_id` 为 null。
- `message.send` 忽略 `metadata` 等无关字段。不支持的 `attachments`、`files` 以及格式错误的 `images` 或 `reply_to` 仍返回 `invalid_params`，防止丢掉附件或引用后直接发送正文。
- 对于发送，控制通道单独使用时只知道入队结果。Hook 不等待投递、不去重、不补发。断连、没有看到回显或结果不明时由调用方核对。投递失败和重试草稿沿用官方 TUI 行为。
- 错误示例为 `{"id":"4","error":"stale_room"}`。换房、手动草稿冲突、无效目标或参数分别返回 `stale_room`、`draft_conflict`、`reply_unavailable`、`invalid_params`。未入队返回 `not_queued`，派发失联返回 `unavailable`。握手版本不符返回 `unsupported_version`，只读时发送返回 `unknown_method`。

取消发送开关并重启恢复只读。需回退 v1 时搭配旧版客户端和 `runtime/bin/codex-dot-hook-h3a2`。若保留文字和引用并停用发图，可切回 H3b 构建。

### 图像和运行方式

**H3b 按需收图**　合并原 H3b-1 和 H3b-2。接收方为本次会话创建临时目录并设置 `CODEX_DOT_IMAGE_DIR` 与 `CODEX_DOT_CONTROL_SOCKET`。握手返回 `image.download` 即可使用，无需开启发送或图形终端。去掉目录变量并重启即可回退。

```jsonl
{"id":"1","method":"initialize","version":2}
{"id":"1","result":{"version":2,"capabilities":["room.current","image.download"]}}
{"id":"2","method":"image.download","room_id":"room","generation":"1e61e9ea-9e7c-4ee0-be9b-3bba6fb49be8","file_id":"red"}
{"id":"2","result":{"file_id":"red","path":"/tmp/dot images/.tmpABC123.png"}}
```

- H2 提供房间、代次、消息 ID 和有序附件。调用方从 `files[].id` 选一张，带回房间、代次、文件 ID。已知 ID 时可单独使用控制通道。服务端按房间决定文件可用性，下载不依赖可见区域、作者或当前历史页。
- 控制通道逐条响应。每次请求独立取图，直接写出官方文件接口返回的字节。官方预览可能另取同一张图片。成功表示已写出服务端返回的内容，空文件和无法解码的内容由接收方按不可展示处理。切房、停放或读到控制通道 EOF 时取消等待并释放临时文件。强制退出可能残留文件，启动方清理本次目录。
- 通过请求 ID、消息 ID 和文件 ID 把结果关联到原附件。带空格的路径可写为 `![Dot 图片](</tmp/dot images/.tmpABC123.png>)`。失败保留附件和原文。Pi 如需持久展示，应在文件有效时接纳图片，历史记录使用稳定附件引用。Orca 实际渲染留待 N4d。
- 2026-12-21 用 H3b 初验构建实测 `--no-alt-screen`，事件和下载开启，发送关闭。主房间首帧 2.626 秒。选取 H1 的既有测试回图，从控制请求到路径返回 1.245 秒，PNG 384×256、2316 字节，左蓝右红。停放后清理成功。各一次采样，无新消息。
- 2026-12-22 修订版 `e395f9d`（arm64 UUID `BFE5CBA3-EB30-3133-B09B-4AD9CD79665A`）只做离线验收。回环对照验证仅在 Replies 中载入的消息可直接引用，下载中停放或读到控制端 EOF 后可释放临时文件，连续请求按序响应。接收方需在使用临时路径期间保持连接。

**H3c-1 单图发送**　沿用控制 v2。`CODEX_DOT_ALLOW_SEND=1` 现在也允许控制端按路径选择 TUI 可读的本地图片。握手中的 `message.send.image` 标记该能力。下载目录只影响收图。

```jsonl
{"id":"5","method":"message.send","room_id":"room","generation":"1e61e9ea-9e7c-4ee0-be9b-3bba6fb49be8","images":["/tmp/dot images/sample 1.png"]}
{"id":"5","result":{"request_id":"c0de69cc-611f-4c3b-97c1-f5c9d9826aa6"}}
```

- `images` 只传一条非空本地路径，建议用绝对路径。附文字时增加 `text` 字段，保留空白与换行。纯图可省略正文。保留本地图片直到本人回显带上文件 ID，若失败后还要重试则继续保留。
- 入队返回 `retry.request`。图片任务另有本地 `attempt`。首次发送按返回的请求 ID 关联 H2 本人回显。重试时更换图片可能改变发布 ID。官方 `dot/upload.rs` 和 `app/dots/images.rs` 负责更新，Hook 仅暴露入队时的 ID 与本人回显中的实际 ID。Pi 端应持续读 H2，独立等待控制响应。
- 2026-12-22 用 Codex `d2f0aad` 在真实主房间发送两张 768×512 合成图，各一次。纯图 PNG 与带正文 JPEG 从请求到入队均约 0.001 秒，带附件本人回显分别为 5.134、4.649 秒，下载并核对像素分别为 11.370、5.895 秒。上传完成无单独时间戳。纯图测试中客户端在等待下载时暂停读事件，随后只读到半行。重开确认 Dot 收到并询问意图，未重发。图文测试独立读取事件，13.029 秒收到正确的随机六位数和左右颜色。

**H3c-2 多图发送**　沿用 `message.send.image` 和原发送开关，按顺序将本地路径交给同一条草稿。当前最多 10 张，直接引用官方 `MAX_IMAGES`。H3c-1 的握手标记相同，回退到该版时只发单图。多图请求示例如下。

```jsonl
{"id":"6","method":"message.send","room_id":"room","generation":"1e61e9ea-9e7c-4ee0-be9b-3bba6fb49be8","images":["/tmp/blue.jpeg","/tmp/red.png"],"text":"按顺序说出颜色。"}
{"id":"6","result":{"request_id":"dc487bc5-1516-47e6-a4b9-475537cf4882"}}
```

- 回环验收中，双图按蓝、红顺序上传并提交一条消息，H2 回显附件顺序相同。模拟第二张上传失败时只收到控制入队 ID，TUI 显示失败，服务端没有消息提交。已上传的第一张文件可能仍在服务端。没有单独的上传完成或失败回调。
- **长请求**　H3c-2 修订版 `69132d1` 已移除控制通道的 4096 字节行长上限。2026-12-22 用 1000 个汉字和 10 条各 100 字节的图片路径构造 4187 字节请求。初验版收到 EOF，未提交。修订版跨 UTF-8 字符和原行长边界分段接收，10 张图按序上传，提交一条完整消息。本人回显与两次后续查询均正常。接收长行时内存用量随本行长度增长，处理后释放。
- 发送和下载都使用现有 TUI。接收端需要并行读取 H2 和控制响应。保留现有写入时限的用途是释放卡住的本地连接，不能用它判断 Dot 回复超时。

手动模式保留可见终端。一期 N4g 由 Server 显式托管实验 TUI，使用独立 Home 和 PTY，复用官方开房流程，PTY 只承载官方界面，业务交互走两个 socket。macOS Server 启动时指定 `DOTS_TUI_ROOT` 才启用托管。系统 Expect 持有 PTY，Server 给该次实验 TUI 设置 `CODEX_DOT_OPEN_PRIMARY=1`，TUI 首次启动建立会话后派发与 `/dot` 相同的官方开房事件。模拟按键仅用于验收。Orca 原生 Chat 仍是独立备选。

托管启动沿用 Hook 的控制握手，远端房间另看 `ready`。退出时保留进程归属记录，等 Expect 收回 TUI 才清理。退出超时会阻止启动第二组。操作步骤见 [Codex Dot 本机运维](https://github.com/hoholidayx/codex/blob/codex-dot/docs/dot-operations.md)。

### 临时图片交接

Codex [`536a4b5`](https://github.com/hoholidayx/codex/commit/536a4b5f2b2b437a4309889502adf989413057e9) 新增可选控制方法 `message.send.paste`，调用方传 `{ images, text, paste: true }`。旧版会明确拒绝该方法。调用方拥有长期稳定路径时，沿用 `message.send`，不额外复制。

- Hook 在阻塞线程调用 `clipboard_paste.rs` 的 `PastedImages::copy`，按序复制完成后交回既有派发入口。复制失败返回 `image_unavailable`，整组不入队。成功响应表示副本已交接且命令已入队。后续控制连接关闭不影响官方上传。
- 首次提交保留控制正文原样。恢复草稿需要官方图片占位及对应 `TextElement`。验证时，缺失占位范围会导致 `prune_local_images_for_submission` 在手动重试时移除图片。现已给两种入口的可编辑草稿补齐范围，保留原有输入框提交逻辑。
- 受管副本按 TUI 进程存活。成功上传、复制中途失败或放弃草稿都可能有副本留到正常退出。强制结束可能残留文件，N4g 可为实验 TUI 单独设置临时目录。下载文件仍由 H3b 管理，生命周期不同。

## Pi 调度与共享上下文

**Server 支持手动换接 TUI、原生图文入队、引用、按需取图和 SSE 订阅。Plugin 已验证固定入口、单聊绑定及异步文字收发。** pi-dots 的 `src/adapters/dots/` 保留原生收发与回复关联，`src/server/` 管理 HTTP 和服务进程，`src/server/openai/` 负责 Chat 与 Images 转换。下图为接入 Plugin 后的目标。先接 Dot 一个后端，继续独立于 Dots Bridge。

```text
CC Switch ── 配置 Pi 模型目录与地址 ──→ Pi
Orca 单聊 ── 固定入口 pi-dots ───────→ Plugin（Pi 内）
                                       Orca 适配器 ⇄ 调度器 ⇄ Pi 分支与会话媒体
                                                       │
                                               原生派发 ↓ ↑ 独立事件
外部客户端 ── /v1/* ──→ Server 的 OpenAI API       /native/*
                                └──────────┬───────────┘
                                    同一个 Dot Adapter
                                           ⇅ 两条 Unix socket
                                    自编译 Codex TUI ⇄ Dot
```

### 组件职责

| 组件 | 负责 |
| --- | --- |
| CC Switch | 维护 Pi 的 Provider、入口模型 ID 和服务地址。建议使用独立 Provider，避免处理器影响其他模型 |
| Plugin 内的 Orca 适配器 | 只读核对 Orca 受理原文、当前开轮、会话、分支和附件顺序。将入队状态与后到的助手消息分别交给 Pi 展示 |
| Plugin 调度器 | 识别配置的 Provider、模型 ID 和协议。决定实际后端、该后端的输入和完成条件，维护唯一的 Pi 主历史。静默切换后端时不切换 Orca 模型或会话 |
| pi-image-mrg | 管理 Pi 会话媒体、上传预览、回复原件、按轮加载和清理 |
| Server | 顶层提供 OpenAI API 和原生消息与事件接口。按调用指定的后端转发，管理连接、分发事件和按需取图。不读取 Orca journal 或 Pi 历史 |
| Dot Adapter | 复用 Hook 的房间、发送、回显、直接引用关联和附件能力。无 HTTP 路由、模型目录或 Pi 会话逻辑 |
| 自编译 TUI | 沿用官方登录、房间同步、收发和预览。支持手动启动或由 Server 显式托管独立 PTY |

### 模型入口与接管

| 模型 ID | 调用方和语义 |
| --- | --- |
| `pi-dots` | CC Switch 配置的固定入口。Plugin 在 Pi 内接管，实际后端可逐轮变化。未接管时，Server 拒绝将此 ID 当作普通 Chat 转发，避免将注入内容或摘要送给 Dot |
| `dots` | 标准客户端调用 `/v1/chat/completions`，等待直接引用的文字答复 |
| `dots-image` | 标准客户端调用 `/v1/images/generations` 或 `/v1/images/edits`，等待符合条件的图片 |

示例基址为 `http://127.0.0.1:8787/v1`。CC Switch 负责模型配置。Plugin 沿用 Pi 的 `registerProvider` 为已有专用 Provider 挂接 `streamSimple`，不新增目录项，也不通过 Orca 切换后端。当前 `/v1/models` 列出后两项。[N4d-1 配置示例](https://github.com/hoholidayx/pi-dots/blob/main/docs/dot-adapter.md#n4d-1-固定入口)的 Provider 与模型 ID 均为 `pi-dots`，协议为 `openai-completions`。Pi 1.8.0 无其他凭据时用 `local` 占位，Server 仍免密。加载扩展或探测目录不建立绑定、不向 Dot 派发。

在 `session_start` 查找已有模型，仅对匹配项接管调用。其他扩展已提供原生 Provider、模型目录或调用处理器时跳过。Pi 1.8 合并同名注册，退出时按回调识别本插件的处理器，撤销后恢复其他扩展追加的配置。单独追加显示名不妨碍重载后使用新版处理器。建议使用专用 Provider，同 Provider 同协议的其他模型会经原 `streamSimple` 处理，完整 `stream` 的调用参数可能变化。

N4d-2 共用 `src/pi/turns.ts` 的输入、开轮和分支核对，旧 Bridge 仍由 `src/pi/routing.ts` 处理。新入口 `src/pi/dot-chat.ts` 向 `/native/messages` 提交绑定的房间 ID、代次与本轮受理的文字或图片。收到匹配的 202 入队回执即结束 Pi 当前轮。未向模型提供入队状态正文，不等远端答复，不自动补发。

N4d-3 由 `src/pi/dot-room.ts` 提供当前绑定。加载时不订阅，未绑定时在本地拒绝。旧 Bridge 收件箱启用时由旧插件处理绑定命令。插件缺席时 Pi 仍可将请求发到配置地址，由本机 Server 按模型 ID 返回 400。验收时只临时切换 Novia Dot 的插件与 Pi 模型入口，已恢复。

N4d-4 复用 Orca 本轮受理的原路径和 Pi 缩放前的图片序列。桌面选择器可直接引用文件，托管图仍核对认领记录。含临时文件时整组使用 `message.send.paste`。来信按附件顺序取原图，由同会话 `pi-image-mrg` 保存后在一个气泡中展示。取图失败保留文字与占位，同 ID 后续推送不另开气泡。桌面已验证退出 TUI 后原气泡仍可预览。

N4d-5 联调直接复用本地气泡、历史投影和两个图片插件的现有行为。Novia Dot 桌面接本机模拟房间，用户双图入队一次，连续五次展示均未重载用户图。Pi RPC 在两种加载顺序下核对普通模型与摘要输入，回图只留编号占位，主动 `read` 或重新附图时才加载图片。用户上传的历史引用由 pi-image-mrg 处理。pi-image-generation 在已接管的 Provider 上暂缓投递，切回普通模型后可完成本地展示。

### Orca 入口的异步收发

Orca 适配器位于 Plugin 的输入和展示边界，复用 `src/orca/journal.ts`、`binding.ts` 和 Pi 的开轮核对。它向调度器提供经核对的本轮输入及来源，向 Pi 返回状态或助手内容。Orca、Pi 核心和 Codex Hook 都无需理解调度策略。

1. **先绑定，再派发。** 在单聊执行 `/dots bind`，将当前 Pi 会话、分支与前台房间关联，用 SSE 首个 `room` 事件同时确认订阅与前台视图。同一个 Server 同时只接受一条绑定订阅，新会话可直接执行 `/dots bind` 接管。持久绑定修订仅在源码离线验收，部署前仍沿用原先手动解绑流程。未绑定、来源不明或前台已失效时停止本次派发，不回退到标准 Chat。
2. **入队结束本轮。** 调度器识别“Orca 入口 + Dot 后端”，通过原生发送取得官方 `request_id`，沿用现有异步体验。只等待本次交接结果，不调用等待答复的 `startReply`。明确拒绝显示失败，提交后断开且结果未知显示“入队待确认”，不自动重发。状态行和本人回显均不作为助手回复。
3. **回信独立接纳。** 事件订阅随绑定存活，早于入队响应的来信也走同一条路径。Server 按房间和稳定消息 ID 去重。Pi 忙时等可安全追加再展示。直接引用通过本人回显和绑定后当前分支的入队记录核对。文字、纯图和图文均按同一规则接纳。无引用的实时来信仅在绑定和来源可确定时作为独立助手消息接纳，不猜测终答。来信本身不启动外部推理。
4. **生命周期分离。** 结束当前轮不关闭订阅。切换内部后端不换绑。`/dots unbind`、分支失效或 Plugin 退出停止该目标的接纳，Server 和标准 API 继续运行。持久绑定修订在原单聊 Pi 进程启动后自动续接，停放或断流时等原房间恢复。切分支或手动解绑后停止恢复。绑定使用 Node HTTP 流，静默期间不受 Pi 全局请求空闲超时影响。Server 进程内保留已见的 Dot 消息 ID，覆盖未绑定期间和同房重接。旧 ID 重放不进入新绑定，Server 重启后记录清空。

### Server 的原生接口

| 本机接口 | 约定 |
| --- | --- |
| `GET /native/room` | 查询当前房间、代次与可用状态 |
| `POST /native/messages` | 传 `room_id`、`generation` 和本轮 `text` 或有序本机图片路径 `images`，可带 `reply_to`。Plugin 另传 `binding_id`，Server 读完正文后拒绝旧绑定的请求，不向 Hook 传该字段。临时图用 `paste: true` 交接。TUI 入队后返回 202 和 `request_id` |
| `GET /native/events` | SSE 的 `room` 事件给出当前状态与视图变化，`messages` 区分本人回显和实时来信。标准 Chat 保持非流式 |
| `GET /native/events?bind=replace`、`bind=resume&owner=…` | 显式接管返回的首个绑定 ID 标识归属。续接只允许同一归属和房间，重新分配本次 SSE 的 `binding_id`。旧归属返回 409。插件解绑通过 `DELETE /native/events?owner=…` 释放对应归属 |
| `GET /native/events?bind=1` | N4e 复用同一 SSE 订阅，首个 `room` 帧附带 `binding_id`。前台未就绪返回 503，占用返回 409。绑定随前台视图或连接结束而释放，普通观察订阅可并存 |
| `GET /native/files/{id}` | 查询参数传来信的 `room_id` 和 `generation`，按附件 ID 取图片原始字节。Plugin 通过同会话的 `saveReply` 保存原件 |

Server 独占一对 Hook socket 和一个 `adapter.events` 读取循环，[S3a 原生订阅](https://github.com/hoholidayx/pi-dots/blob/main/docs/dot-adapter.md#s3a-原生文字与事件)与标准调用共享事件流。[S4 分流](https://github.com/hoholidayx/pi-dots/blob/main/docs/dot-adapter.md#s4-双入口分流)复用入队 ID、本人回显和直接引用。已识别的标准回信从 SSE 省略，包括取消或超时后的迟到回复。Plugin 只从 `incoming` 取来信并核对绑定。推送时引用目标尚未确认、ID 冲突或标准等待期间的无引用消息单列为 `unattributed`，不自动写入 Pi。断流后重新订阅只取得当前状态，不补投历史。

### Server 的 OpenAI 兼容入口

**A2a 进程内调用和 A2b 本机 HTTP 共用非流式文字转换。** `chat.ts` 的 `chatCompletion(adapter, room, body, signal)` 接受模型 `dots`，返回 `{ status, body }`。宿主传入前台房间与 `AbortSignal`，并持续消费原生事件。兼容层通过 `startReply` 取得可立即取消的等待，复用 `sendForReply` 的入队和直接引用关联逻辑。普通 `send` 仍只返回入队结果。

在 pi-dots 目录运行 `npm run dots:http -- start`，默认只监听 `127.0.0.1:8787`。多个 HTTP 客户端可共享 Server，每份 `env` 只供一个实验 TUI 使用，以免两个进程分别占用控制和事件通道。

更换 TUI 时退出旧 TUI，等 `status` 显示 `disconnected`，再运行 `npm run --silent dots:http -- env` 取得新路径并启动新 TUI。Server 保留 PID 和端口，旧等待以 503 结束，新首屏只建基线。显式 `restart` 会替换 Server 进程，客户端应使用新连接检查 `GET /health`。详见 [启动、状态与回退](https://github.com/hoholidayx/pi-dots/blob/main/docs/dot-adapter.md#a2b-独立-http-服务)。

独立进程无需 Pi、Orca journal、CC Switch、图片插件或 VPS，仍需有登录的实验 TUI 打开前台房间。导入模块、扩展加载与模型目录探测都不启动监听、不发消息。

- A2a 的进程内调用保留为独立调用和测试能力。S1 已将 OpenAI 协议转换上移到 Server。后续 Plugin 通过 Server 的原生接口收发，不在 Pi 进程内再次调用 `listenDots()`。

- `GET /v1/models` 列出 `dots` 和 `dots-image`，`POST /v1/chat/completions` 支持非流式文字。请求头到达时记录当前前台视图。读完正文后若已停放再恢复，即使房间和代次相同也不投递。只提取末项 `user.content` 的字符串或 `text`、`input_text` 文字段，按序直接拼接。混入其他段时整轮拒绝，忽略历史、system、工具定义、元数据及以前的工具结果。末项是工具续轮或没有可用输入时直接报错，禁止倒查旧 user。Plugin 接管的 Orca 单聊走原生派发。外部调用方自己提供本轮输入，API 无法从拼接后的 prompt 还原 Orca 原文。
- 共用 `send`、`selfEcho` 和 `incoming`。入队 ID 只表示受理。官方重试可能沿用同一 `request_id`，每次本地调用独立等待。按房间、代次和请求 ID 找到本人消息后，来信的 `reply_to` 指向该消息时才有直接关联。等待期间若同一请求 ID 对应两个不同的本人消息 ID，或多个调用无法区分，则停止归属，来信保留为独立事件。同一 Hook 连接以房间和请求 ID 识别重试，停放不会抹去已用 ID。跳号后收到恢复帧视为前台中断，普通跳号只重建消息基线。首屏、恢复和补齐中的消息不作为新回复。早到的本人回显离开快照后，仅供当时已发出的调用匹配。重复快照不会把它分给后发调用。
- 匹配到直接引用时，适配器等当时仍在途的发送核对请求 ID。取消只结束本次等待，已派发命令的迟到回执仍参与核对。重叠调用可能等到自己的期限。重复 ID 导致归属冲突时，仍在等待的 HTTP 调用返回 503，原生来信保留。匹配后新发的命令不参与该次核对。
- **A2 首版只认直接引用。** [A1b 的七轮回环对照](codex-dot-delivery-plan.md#单段验收记录)中，即使只有一个请求在等待，取下一条来信仍有三次误配。只认直接引用没有误配，但漏掉两次无引用答复。真实主房间也观察到无引用文字只进入事件流，取消后到达的直接引用仍可读取。普通文字和纯图都可能缺少 `reply_to`，同步调用可能因此超时。S4 在标准等待期间把此类无引用消息保留在 `unattributed`。等待结束后的无引用答复与主动来信在协议上无法区分。
- 不支持的输入返回 400，零投递。Chat 的首条直接引用只有图片或无有效文字时返回 502，图文只取文字。无前台房间、通道断开、发送失败或归属冲突返回 503。入队或回复等待超时返回 504。进程内主动取消抛出取消原因。HTTP 在读完请求后开始计时，默认 60 秒，客户端断开会取消本地等待。502、503、504 响应带 `x-should-retry: false`。调用方仍可设置 `maxRetries: 0` 避免连接错误触发重发。取消只释放本次等待，已发送内容不重投，迟到的控制响应仍按序读取。首版不实现 Responses。
- **A3a 图片生成**　`POST /v1/images/generations` 只派发 `prompt` 原文。生图和编辑共用 `sharp`，解码器加载失败时在派发前返回 503 `image_decoder_unavailable`。复用 A1 的直接引用匹配，收到文字或明确的非图附件后继续等图。同一帧按展示顺序取第一条含图的直接引用，按附件 ID 去重，同条多图返回 502。后续独立消息留在事件流。按 ID 调用 Hook 下载，确认是可解码的静态 PNG 后返回 `{created, data: [{b64_json}]}`，不返回路径或文字。到期仅有关联文字或非图附件返回 502，无关联回复或下载超时返回 504。下载期间收到前台失效事件立即返回 503，迟到的控制响应仍按序消费。独立服务不读写 Pi 的媒体目录。
- **A3b 图片编辑**　`POST /v1/images/edits` 按[迁移清单](codex-dot-delivery-plan.md#a3-图片接口迁移)读取 multipart，非法 UTF-8 文本或与文件内容不符的明确 MIME 声明返回 400。未声明类型时按图片内容识别。有序参考图与提示一起交给 `message.send.paste`。控制响应或连接结束后释放 API 暂存文件，取消 HTTP 等待不提前释放。官方 `PastedImages` 持有供上传和手动重试的副本。按本人回显的附件 ID 排除原图。候选图早到时等同一条回显补齐参考图 ID，到期仍缺 ID 返回 502 `image_invalid`。新增结果沿用生图规则。旧版 TUI 缺少交接能力时返回 503，不重发。Chat 识图输入与 Chat 流式响应单独排期。

### Pi 图片处理与本地展示

**优先遵循 pi-image-mrg。** 用户上传和原生 `read` 由图片插件处理，Pi 会话保存引用。当轮视觉请求按需临时加载，历史图片沿用插件的路径或占位策略。Plugin 经 Server 将本轮核实的原图按序交给本机 TUI，远端收到有序附件。回图交给会话级 `saveReply` 保存，展示使用受管文件的 Markdown 绝对路径。临时文件、图片字节及助手展示用路径不拼入调度器的下一轮输入。

Pi 的 `context` 先于 `context_with_system`。本地展示回合没有新 user，直接交给图片插件会再次加载上轮附图。pi-dots 在确认本会话的本地展示后，向后续处理器返回空的非系统消息副本，正文由本地 Provider 提供。保留真实历史和普通模型按轮读图能力。Dot 专用路由停止预热，避免重放请求。具体联测见[交付计划](codex-dot-delivery-plan.md#n4d-图文单聊)。

### Plugin 内部调度接口草案

以下为 N5 的 Pi 内部接口草案。Plugin 内的客户端通过 Server 原生接口派发与接收事件。Orca 适配器处理单聊输入和展示，Server 负责连接与回执关联。首版无需实现通用调度框架。

```ts
type DotDispatch = {
  callId: string
  bindingId: string
  input: { text: string, images: readonly string[] }
  replyTo?: string
}

type DotEvent =
  | { kind: "delivery", callId: string, status: "accepted" | "confirmed" | "unknown" | "failed" }
  | { kind: "result", bindingId: string,
      messageId: string, callId?: string, text: string, attachments: readonly string[] }

interface DotClient {
  dispatch(request: DotDispatch, signal: AbortSignal): Promise<{ requestId: string }>
  events(bindingId: string, signal: AbortSignal): AsyncIterable<DotEvent>
}
```

`bindingId` 指向已打开的 Dot 房间、Pi 分支和绑定代次，发送时无需再次选路。调度器根据适配器记录来源。图片与附件字符串为受管引用。适配器只解析当前任务获准的引用。先订阅事件再发出请求，事件流按绑定存活。`dispatch` 成功返回 TUI 入队 ID 即可结束本轮，后续状态由事件更新。明确拒绝和结果未知由调用方分别展示。结果的 `callId` 可空，只有可验证的对应关系才能填写。订阅取消和某次调用停止等待分别处理，避免取消一个任务导致同会话的其他结果丢失。

### 同一份历史，不同的调用输入

Plugin 内的 Orca 适配器先从已受理的原始输入核对工作区、会话、代次、Pi 分支、消息 ID 和有序附件，再生成每个后端自己的调用。原始输入无法确认时停止本次 Dot 发送，避免误发拼接后的 Pi prompt 或上一条消息。多后端并行时每个调用读独立副本，不能原地裁剪其他模型要用的历史。

| 调用目标 | 传入内容 | 返回主历史的内容 |
| --- | --- | --- |
| 前台 Dot | 用户指定的本轮原文或明确选中的片段、选定图片、可选的原生回复引用。省略系统提示、历史、摘要、工具定义和结果、Orca 注入 | 接纳的 Dot 正文与有序附件引用，支持纯图、连续回复和延迟来图 |
| 常规模型 | 按预算选择系统指令、历史或摘要、所需成果、本轮输入和支持的工具 | 该次正式回复或需要保留的工具结果 |

同一用户消息可明确分配给多个后端。一个调度决定可以有多个独立调用，每次调用独立记录状态。并行调用读取同一历史版本，串行调用可在上一步结果提交后重新组装。已发出的请求不因迟到消息被改写或重发。单个后端失败只更新自己的状态，不让其他已成功的后端重跑。

### 结果怎样回到主上下文

1. **先绑定，后发送。** 用会话、代次、分支锚点和用户条目确定归属。每次派发分配本地调用 ID，关联传输层请求 ID。锚点用于判断原分支是否仍在当前历史上，不能用当前焦点替代。原用户消息只记录一次，本人从 Dot 房间返回的回显只更新投递状态。
2. **按来源接纳。** 明确引用本端发送的 Dot 回复回到该分支。没有引用的实时来信在唯一前台绑定有效、来源与时间范围明确时，按独立 Dot 消息加入该分支，不强行归为某次派发的终答。多端插话、断线缺口或换绑导致归属不清时先待确认。旧历史、其他客户端的本人发言及非绑定房间不自动导入。
3. **每条结果只进入一次。** 主记录保留来源、稳定消息 ID、关联信息、时间、正文和附件引用。消息编辑、删除按 ID 更新后续组装结果，已发出的模型请求保持原样。图文分两条到达时各自保留，图片下载完成只更新对应附件。上传进度、已读、发送占位和重复展示气泡不进入模型上下文。
4. **共享与展示分开。** 允许接纳的结果随 Pi 会话保存。即时写入时用助手语义展示，下一轮组装时也可从已保存的来源记录生成助手消息。两个路径使用同一身份去重。模型调用、压缩、分支摘要与恢复必须得到一致语义，不能让一条 Dot 回信变成用户命令。原始图片按调用能力与用户选择传入，文本模型得到说明或占位。
5. **迟到与并发。** 当前模型运行中先暂存异步结果，待 Pi 可安全追加时写入，避免拆开工具调用和结果。普通模型切换后仍允许同分支接收。分支已回退、会话被删或换绑时不写到新的活动分支。收到消息本身不自动启动模型，避免多后端互相触发。

### Pi 现有机制与实现风险

- 调度器对每次用户提交只核验一次，为分配给不同后端的调用生成独立身份。工具续轮、模型压缩、展示回显和历史重放都不能取得新的 Dot 发送权限。
- 以原生消息身份关联助手条目与展示气泡。当前会话、下轮请求、恢复和摘要均由同一套投影规则处理。
- 本机 Pi 1.8 的 `core/agent-session.ts:2524–2572` 中，`triggerTurn: false` 仍会追加自定义消息。`core/messages.ts:171` 默认按用户消息转换。要测试扩展停用后恢复、无配置启动及其他模型读取。优先验证正式助手条目的可行性，若采用自定义条目则必须验证会话恢复和摘要路径。
- 本机 Orca `3924d2dd8` 的 `src/main/pi/rpc/rpc-dialog-callbacks.ts:21–28,79–88` 忽略普通 `setWidget`。沿用现有会话气泡机制做展示验证。只用于渲染的本地回合不能获得真实后端派发权限。

## 路线 B · Orca 原生 Chat 与标准 Codex 协议

让 Orca 的 Codex Provider 直接启动个人编译版。此路径不经过 Pi。需要另行实现标准协议映射，并分别验证房间身份、消息去重、引用关系和发送确认。

```text
Orca 原生 Chat
    ↕ 标准 Codex App Server 协议（stdio）
codex-dot app-server
    ├─ 普通编程会话 → 保留上游 Codex 行为
    └─ 显式选择的 Dot 会话 → 房间消息适配 → 原生 Dot 通信
```

### 已核对的 Orca 行为

2026-12-20 对照本机安装的 `1.4.315` 和上游 [v1.4.316](https://github.com/stablyai/orca/releases/tag/v1.4.316) 启动源码。已核对命令解析与参数处理，尚未替换实际 CLI 或验证 Dot 在原生 Chat 中的显示效果。

- **指定程序。** 在 Settings → Agents → Codex → Command 填写可执行文件的绝对路径，例如 `/Volumes/WorkSSD/projects/codex/runtime/bin/codex-dot`。该路径现为原版基线，只说明路径格式，尚无路线 B 的协议映射。Orca 会追加 `app-server`，命令栏无需重复填写。[设置入口](https://github.com/stablyai/orca/blob/v1.4.316/src/renderer/src/components/settings/agents/launch/AgentCatalogRow.tsx#L332-L342) · [启动参数](https://github.com/stablyai/orca/blob/v1.4.316/src/main/codex/structured/launch/codex-structured-launch-resolution.ts#L268-L280)
- **连接方式。** 自定义命令不进入共享 App Server 池，原生 Chat 会过滤 `--remote` 和 `--remote-auth-token-env`。该入口支持启动兼容程序，未发现直接填写已有服务器地址或单独注册 Dot Provider 的设置。[进程选择](https://github.com/stablyai/orca/blob/v1.4.316/src/main/codex/structured/acquisition/codex-structured-connection-opener.ts#L116-L135) · [参数过滤](https://github.com/stablyai/orca/blob/v1.4.316/src/main/codex/structured/launch/codex-structured-launch-args.ts#L17-L31)
- **目录隔离。** Orca 优先使用账号绑定的目录，其次才是环境变量 `CODEX_HOME` 和系统默认目录。独立进程仍可能打开官方数据库。历史来源设置 `codexSessionSourceHome` 只影响历史发现。先在隔离测试配置中核对有效目录、账号和实际打开的文件，不能直接套用路线 A 的环境变量方案。[账号目录选择](https://github.com/stablyai/orca/blob/v1.4.316/src/main/codex/structured/launch/codex-structured-launch-resolution.ts#L177-L189) · [设置作用域](https://github.com/stablyai/orca/blob/v1.4.316/src/shared/settings/global-settings-types.ts#L377-L388)

### 协议映射设想

下表是待验证的适配设计。仅开启 `tui_dots` 不会给标准 App Server 增加 Dot 房间功能。

| 标准交互 | 拟议行为与边界 |
| --- | --- |
| `initialize`、`model/list` | 保留正常握手及原模型列表，试验增加一个 Dot 选项。核对 Orca 能否发现、选择和保存该选项 |
| `thread/start`、`thread/resume` | 新建 Dot 专用线程，显式绑定账号与房间。恢复时校验绑定。禁止把既有编程线程的历史转发给 Dot |
| `turn/start` | 仅提交可确认来源的本轮用户原文和选定附件。无法区分用户输入、系统注入和工具结果时拒绝发送 |
| `item/started`、`item/agentMessage/delta`、`item/completed` | 仅将归属明确的回复映射为消息项。完整正文一次交付，后续编辑按消息 ID 核对，避免把整条消息反复追加 |
| `turn/completed`、`turn/interrupt` | 分开验证发送确认、回复完成和本地停止等待。不能将发送成功当成 Dot 任务完成，也不能宣称停止等待已取消远端任务 |

**关键难点是没有活跃轮次时的消息。** 用模拟房间分别发送主动推送、连续两条回复、延迟到达的图片和无引用消息。检查 Orca 能否独立展示并在恢复后保留正确顺序。如果只能挂在最近一轮下，记录该能力缺口，不能伪造用户输入、猜测回复归属或让轮次永久处于执行中。

### 试验和回退

1. 记录原 Command、参数、环境覆盖及账号选择。在隔离的 Orca 测试环境使用模拟房间。仅更改测试环境的 Codex 启动命令，保留系统 PATH 和 ChatGPT 安装包。
2. 并行打开普通编程会话与 Dot 会话。验证模型发现、新建、恢复、工具审批、取消及关闭，检查两边的消息、账号和数据目录。B 的普通编程线程仍需与 Dot 分隔，路线 A 选定的 Pi 分支共享规则仅适用于 A。
3. 核对当前房间关闭后订阅确实停止，切回普通模型不会把 Dot 内容带入编程上下文。桌面端和手机端的展示、同步范围及持久化分别验收，首期个人本机范围内不默认启用跨设备同步。
4. 退出实验会话，恢复原 Command、参数、环境及账号选择。新开普通 Codex 会话验证实际程序路径、模型列表与恢复能力。实验线程留在隔离环境，不交给官方版自动恢复。

优先实现路线 A。路线 B 的试验不阻塞 A，当前不切换任何默认入口。

## 合规风险评估

**按操作目的和数据流判断风险。** 用户主动打开房间，客户端自动排版、收取当前房间推送、处理重连，这些行为服务于同一次交互。用本机 socket 在进程间传递消息，不足以单独判定为违规提取。判断还要看访问权限、请求由谁触发、关闭视图后是否继续运行，以及数据是否被持久化或提供给其他用途。

以下按个人自用、不分发、单账号的场景评估。风险等级是本方案的工程判断。真实房间的访问授权单独列出，适用于所有联网功能。

| 场景 | 评估 | 判断依据与范围 |
| --- | --- | --- |
| 修改开源展示层、本机编译、合成数据测试 | 低，源码许可明确 | 不访问在线房间，保留原许可声明 |
| 将已获准显示的消息交给本机 Orca 渲染 | 较低，限当前交互 | 同一用户、同一会话、按需展示。仅限单纯展示，跨模型使用单列评估 |
| 结果进入 Pi 历史并按调度交给其他模型 | 增加了持久化和后续发送范围 | 明确会话保存、可选后端、附件处理与同步范围。只将接纳的成果交给选中的后端，不沿用仅本机展示的风险判断 |
| 本人发消息、查看当前房间推送、翻页或打开附件 | 属于交互式客户端用途，具体接入授权待核实 | 沿用原生权限和用户操作，程序自动完成传输本身不构成批量归档 |
| 关闭界面后继续监听、自动答复或执行任务 | 需另行评估，超出本方案 | 需区分用户授权的后台任务与其他主体触发的请求，核对所用能力允许的范围 |
| 自动遍历历史、批量下载附件、建立独立消息档案 | 提取风险高，排除 | 目的和保留范围超出当次交互，涉及服务条款的数据提取限制 |
| 把个人订阅转换成通用模型接口、共享给其他用户 | 排除 | 第三方 ChatGPT 订阅授权明确限制通用 API 转供和代他人调用 |

### 依据和仍需确认的事项

**源码许可。** 该版本的 [LICENSE](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/LICENSE) 和 [NOTICE](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/NOTICE) 支持基于 Apache 2.0 授权代码做个人修改和本机编译。保留原许可和声明。如将来分发，另核对修改标注、第三方依赖及商标要求。

**官方客户端集成。** [Codex App Server 文档](https://developers.openai.com/codex/app-server/)明确支持自建客户端使用公开协议处理会话历史和流式事件。本方案借用这种分工。当前版本的 Dot 房间独立于编程线程，对应版本的官方 App Server 协议中未找到 Dot 房间方法。H1 仅输出 TUI 本地快照。

**自动化与提取。** [个人服务条款](https://openai.com/policies/terms-of-use/)限制自动或程序化提取数据及输出，条文没有把限制限定在全量或批量操作。另一方面，[Sign in with ChatGPT 条款第 3.1 节](https://openai.com/policies/sign-in-with-chatgpt-terms/)在适用的订阅授权范围内允许用户本人操作及明确授权的自动化，后台使用要求事先取得明确同意。程序参与传输、用户同意后台任务和某项服务允许被访问，是三个需要分别判断的问题。

**真实房间访问。** 本方案计划复用个人编译版 Codex 自身的登录流程。若另行注册第三方应用，其[订阅使用授权](https://developers.openai.com/siwc/token-sharing-open-source/)限于符合条件的请求，不授予 ChatGPT 会话访问权。不能直接据此认定修改版前端已获 Dot 房间访问授权，也不能据此断定仅更换本机展示方式必然违规。尚待确认的是具体账号和适用协议是否允许将原生房间消息交由个人编译版的另一前端展示。

## 实施顺序与验收

路线 A 分段独立验证。详细步骤和状态统一维护在[分段计划](codex-dot-delivery-plan.md)。路线 B 与桌面端替换试验均不在本轮范围内。

| 工作 | 可停下验收的成果 |
| --- | --- |
| TUI Hook H1–H3 | 结构化快照 → 来源与生命周期 → 可选的文字和图片能力。全程可脱离 Pi |
| pi-dots Server | S1 已完成 OpenAI API 分层，S2 已通过合成 TUI 重接验收。S3a 完成原生文字与事件离线验收及实房抽测。[S3b 图片与引用](https://github.com/hoholidayx/pi-dots/blob/main/docs/dot-adapter.md#s3b-原生图片与引用)已通过实验 TUI 回环及真实主房间抽测。临时双图入队后删除源文件，收到的 PNG 左蓝右红，顺序正确。S4 已通过 SDK 与实验 TUI 的回环验收。真实主房间并发同文两条，SDK 与 SSE 各收到对应的直接引用 |
| pi-dots Plugin | N4d-1 至 N4d-5 已验证桌面异步图文与连续展示，手机真机另验。N4e 已通过跨进程绑定和桌面复验。一期 N4g 已通过 Server 和真实 TUI 回环联测，本机 8787 已启用托管并通过真实主房间收发验收。原 N4f 剩余的 Pi 历史恢复验收并入二期 N5b，静默调度也留在二期。Dot 的上下文始终由远端维护 |
| 共存与实机 N6 | 临时目录中验证故障和回退。真实账号按已完成的能力分别验收，报告区分原版、Hook 与 Pi |

### 多客户端共存验证计划

前两项纳入 N6a，可随对应组件提前验证。后四项纳入 N6b，真实账号项单独核对测试范围和授权后再进行。保留 ChatGPT 桌面端与 Orca 原有 Codex 会话，使用本人选定的测试房间和可辨识的测试消息。记录客户端版本、事件顺序、消息 ID 对应关系和计数，不记录凭据、正文或附件地址。

| 场景 | 操作与通过条件 |
| --- | --- |
| 原版与个人版并行 | 分别启动两个版本，交换启动顺序，核对可执行文件、实际配置、打开的数据库和通信端点。分别退出、重启实验端，官方会话与 Orca 现有 Provider 仍能使用 |
| 升级、崩溃与回退 | 在临时环境中模拟一端升级、子进程中断和插件重载。确认无残留订阅或重复进程，另一端可继续工作，回退不读取其他版本的数据目录 |
| 同账号双端在线 | ChatGPT 与实验端先后打开同一房间，再交换顺序。两端分别发一条消息，核对两端均可见且每端每个 ID 只显示一次。若新连接挤掉旧连接，记录为不支持同时在线，停止自动重连竞争 |
| 主动推送与重放 | 两端同时观察一次主动推送，再断开实验端并重连。检查缺口可恢复或明确提示。同一 ID 不重复展示，不同 ID 的同文消息各保留一条，Pi 主历史中无重复结果 |
| 已读与输入 | 分别在前台、后台、滚离末条和关闭视图时接收消息。区分另一端产生的已读同步和本端发出的上报。仅本端实际查看末条后推进已读，仅用户输入时产生输入状态，离开后状态可消退 |
| 凭据与账号切换 | 观察正常登录续期，切换或退出实验账号时检查官方端状态。若登录失效或身份变化，立即停止旧房间收发，清空视图并要求重新选择。不得将旧事件投递给新账号 |

若出现跨目录写入、账号串用、重复外发或影响官方客户端，关闭原生适配器并停止专属进程。其他模型可继续使用原会话。对确认结果未知的发送先核对原消息，不自动补发。

优先关注上游是否新增正式 Dot App Server 方法。若有，先对照上述用例验证能否替换本机扩展。评估期间不提取或转交账号凭据，不修改登录组件，不向其他程序提供通用订阅代理。
