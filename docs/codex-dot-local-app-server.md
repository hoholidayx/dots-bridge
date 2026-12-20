# Codex Dot 本机前端与 App Server 方案

2026-12-20 · 个人客户端研究方案 · 尚未实现或部署

**将 Orca 作为个人自用的 Codex Dot 前端。** 用户在 Orca 中选择自己的房间、发送消息、查看实时回复和主动推送，需要时才向前翻页或打开附件。个人编译的 Codex 负责会话通信，Orca 负责交互和展示。本机展示接口 只传递当前视图需要的结构化数据，保留原始 Markdown、消息身份、引用关系和附件顺序。

## 首选方案与备选路线

**首选路线 A。** 保留官方 Dot Client 通信层和 Dot Room 房间状态层，只扩展前端。先让现有 TUI 并行输出结构化视图，再由 pi-dots 接管交互。路线 B 仅在需要 Orca 原生 Chat 时评估。两条路线都不依赖替换 ChatGPT 内置程序。

| 选择依据 | A · pi-dots 扩展 | B · Orca 原生 Chat |
| --- | --- | --- |
| 进程与协议 | pi-dots 启动专属进程，消费自定义 `dot/*` 事件 | Orca 启动自编译 CLI，使用标准 Codex App Server 协议 |
| 消息表达 | 直接保留房间消息、引用和主动推送 | 需把独立消息映射到线程、轮次和消息项 |
| 对现有 Codex 的影响 | 保留 Orca 原有 Codex 启动设置 | Command 按 Agent 生效，可能影响其他 Codex 会话 |
| 待验证 | Pi 展示、落盘和模型上下文隔离 | 非轮次消息展示、模型切换、账号目录及普通 Codex 兼容性 |

## 使用范围

- 一台 Mac、一个已登录账号、一个用户控制的客户端。修改版仅本机自用，不分发、不收费、不代其他人调用。首版同时只打开一个明确选定的房间。
- TUI 镜像使用独立本机管道，断开只停止输出，原房间由 TUI 管理。独立前端通过子进程标准输入输出交换 JSON-RPC，关闭视图后释放专属订阅，由启动方管理进程生命周期。不开 HTTP 端口，不部署到 VPS，不接入 NAS、Tailscale 或通用 OpenAI API。
- 这是独立实验。现有 [pi-dots 直连方案](orca-pi-integration.md)继续使用 Bridge。新增本机子进程只属于实验客户端，需显式选择。Orca 和 Pi 核心保持不变。
- 沿用 Codex 的登录、房间成员校验、传输、分页、订阅和附件权限检查。改动集中在消息合并后的展示接口，凭据由 Codex 管理，Pi 和 Orca 只接收展示所需的数据。
- 首屏和当前视图内的实时更新可以随打开操作自动完成。历史页由用户上翻触发，附件按需预览。关闭视图即停止接收，不做全历史遍历、批量下载、无人值守归档或自动代答。

## 已验证的能力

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

**可独立编译，优先并行安装。** [对应版本构建说明](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/docs/install.md)列出了 Rust 工具链和 `cargo build` 流程。先固定 `rust-v0.179.0-alpha.5.1`，在 `codex-rs` 构建未修改的基线，验证 CLI、TUI 和 App Server 后再扩展输出。本机为 arm64，检查时 PATH 和默认 Cargo 目录均未找到 cargo。尚未构建或试切桌面端。

2026-12-20 只读核对 ChatGPT `26.1215.41732`。包内 `Contents/Resources/codex-cli/codex-package.json` 标明 `aarch64-apple-darwin`，入口 `bin/codex` 转到 `CodexCLI.app/Contents/MacOS/codex`。进程树显示 ChatGPT 直接启动了 `exec-server`，Spot 启动了 `app-server --listen stdio://`，两者当时均使用内置文件。

| 范围 | 结论与验证边界 |
| --- | --- |
| 终端或 pi-dots | 可用绝对路径选择个人版，单独设置子进程的 `CODEX_HOME`。改变 shell 的 PATH 不能证明桌面应用也已切换 |
| 桌面端的部分启动路径 | 随包 `Contents/Resources/app.asar` 的本地启动逻辑先检查 `hostConfig.codex_cli_command`，也会读取 `CODEX_CLI_PATH`，可解析外部文件路径并优先于内置候选。属于该版本静态观察。尚未验证实际启动时变量能否传入、是否覆盖主应用和 Spot，或是否有稳定的公开配置入口 |
| 覆盖安装包中的文件 | 不采用。主应用和内置 CLI 均由 OpenAI 签名，主应用 `codesign --verify` 当前通过。`Contents/_CodeSignature/CodeResources` 同时列出入口脚本和实际二进制。换成不同内容会破坏[原签名的资源完整性](https://developer.apple.com/library/archive/technotes/tn2206/_index.html)，应用升级也可能覆盖改动 |

即使切换成功，桌面端仍调用自己的服务协议。仅在 TUI 增加输出不会让 `exec-server` 或 `app-server` 自动提供 Dot 事件，也不会让 ChatGPT 界面自动消费 `dot/*`。

**可选验证，独立于路线 A。** 在独立 macOS 测试账号中记录原版进程树和启动参数，再仅对一次冷启动设置 `CODEX_CLI_PATH` 指向未修改的自编译基线。逐个核对主应用、Spot 及其子进程实际可执行文件、服务模式和数据目录。分别检查启动、普通会话恢复、工具审批、辅助程序和退出。未变化的进程单独记录。退出测试实例，去掉变量冷启动，确认恢复内置路径。保留原应用签名和日常账号配置。

### 路线 A 的隔离方案

建议在 `/Volumes/WorkSSD/projects/my-services/` 下分开存放源码、二进制和运行数据。以下为规划路径，尚未创建。

| 用途 | 路径 | 管理方式 |
| --- | --- | --- |
| 官方客户端和 Orca 现有 Codex Provider | ChatGPT 内置 CLI、现有 `~/.codex/` | 沿用当前配置、登录及升级路径 |
| 个人源码分支 | `common/codex-dot/` | 固定上游版本，独立构建 |
| 实验程序 | `runtime/codex-dot/bin/codex-dot` | pi-dots 用绝对路径启动，避免被全局 PATH 或 ChatGPT 更新替换 |
| 实验数据 | `runtime/codex-dot/home/` | 仅为该子进程设置 `CODEX_HOME`，目录限本人访问 |

1. **配置与数据。** 不改 shell、系统环境或 Orca 全局 Provider。启动时核对实际解析的目录，避免 `sqlite_home`、`log_dir`、环境变量或软链接把文件指回官方目录。已有的 `~/.codex_dots/` 存放个人资料，保留原用途。
2. **登录。** 实验实例在自己的目录使用独立凭据存储，按适用的受支持流程单独登录。不复制或链接官方 `auth.json`，不把令牌交给扩展。目录隔离无法保证同一账号的云端登录状态、额度或已读位置互相独立。
3. **独立前端进程。** pi-dots 持有专属子进程和一对 stdio 管道，按视图生命周期启停。避免连接默认 daemon 或占用固定端口。关闭时先取消本视图订阅，再关闭管道并等待子进程退出。超时只处理已核实归属的子进程，禁止按进程名批量停止 Codex。交互式 CLI 调试可用 `--no-daemon`，本机 App Server 使用独立 stdio。
4. **升级与回退。** 官方版和个人版独立升级。个人版升级前用临时目录验证配置、数据库初始化和协议兼容性。启动时若发现程序版本、数据目录或能力不符，停止实验入口。回退使用匹配的程序和数据目录，避免旧程序打开已升级的数据库。

## 路线 A · 官方 Dot 客户端与 pi-dots 前端（首选）

```text
A2 独立前端 · 本机 Orca 单聊
    ↕ Pi 扩展，显式选择原生 Dot 视图
    ↕ stdio，JSON-RPC 2.0
个人编译的 Codex 客户端
    ├─ 本机展示接口，输出当前视图的消息变更
    ├─ 原生房间状态，合并首屏、实时消息和按需历史
    └─ 数据来源（首期模拟，真实连接沿用 Codex 原生实现）
```

从对应版本的开源 Codex 建立个人分支。复用 TUI 内部的 Dot Client 通信层和 Dot Room 状态层，在组装展示单元后、终端排版前增加输出接口。这两层属于内部实现，尚无独立公开的 Dot SDK。原版 TUI 将这份状态渲染为终端行，Orca 前端通过本机事件接收同一份状态。两个前端共用消息处理逻辑，避免另写登录、重试和实时同步协议。

| 源码位置 | 复用内容 |
| --- | --- |
| [transport.rs](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/dot/transport.rs) | 房间成员、消息、分页、发送确认和引用结构 |
| [live.rs](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/dot/live.rs) | 实时通知、重连位置、部分消息与状态更新 |
| [history.rs](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app/dots/history.rs) 与 [sync.rs](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app/dots/sync.rs) | 合并历史与实时事件，由房间状态层处理版本和删除 |
| [irc.rs](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/dot/irc.rs) 与 [upload.rs](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/dot/upload.rs) | 对照渲染结果、附件顺序和预览行为 |

### A1 · 先做 TUI 只读镜像

- 保留原有登录校验、房间订阅、重连和附件传输。TUI 照常接收用户操作，显式启用镜像后通过额外继承的管道输出 JSON 通知，避免 ANSI 混入。镜像不发命令、不推进已读。消费者过慢时合并积压变更，恢复后重新发当前快照，不阻塞终端。
- 在 [paint_dot_messages](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app/dots/history.rs#L284-L363) 的 `visible` 构建后、`prior_len` 前读取 [DotMessageCell](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/dot/irc.rs#L127-L138)。这里已有结构化消息、引用和回执。[回复面板](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app/dots/replies.rs#L409-L438)有独立组装路径，另行验证。
- 快照覆盖当前房间已加载的展示列表，可能大于屏幕实际可见范围。切换、离开或退出登录时清空旧视图。用 `view_id` 和递增的 `revision` 标识变化，重绘不重复推送，翻页不触发新消息提醒。条目离开列表不能推断为远端删除，仅在确认删除后输出删除事件。
- 首期只输出已确认消息。列表包含本地待发回显，后续如需展示，用发送请求 ID 将回显替换为正式消息。沿用[官方发送确认](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app/dots/sending.rs#L299-L346)，避免实时推送和发送响应各显示一次。只投影展示字段，排除本地临时路径、签名地址和凭据。连接和输入状态从原生状态事件单独获取。
- 离线对照原版和扩展版，覆盖重复重绘、发送响应与推送两种先后顺序、图片加载、旧页删除、切换房间及管道断开。要求终端行为一致，无额外网络请求，无重复提醒。

### A2 · 再接入独立前端

提取共享的视图构建函数，保留官方事件循环中处理订阅、定时同步和发送确认的逻辑，将 Pi 的显式操作接到原有打开、发送、翻页和关闭入口。只有此阶段使用双向 stdio。仅增加 A1 输出无法脱离 TUI 独立交互。

[终端绘制入口](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app.rs#L1684-L1689)会触发[附件预览](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app/dots/images.rs#L89-L116)和[已读判断](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/codex-rs/tui/src/app/dots/sync.rs#L339-L398)。新前端需提供实际焦点、遮挡、末条可见性和附件可见范围。Pi 无法提供可靠信号时，暂停自动已读，附件由用户点开。用前后台切换和滚动测试验证。

### 本机协议草案

以下为 A2 自定义方法。A1 只复用通知格式。每行一个 JSON 对象，A2 标准输出只承载协议。诊断信息写入标准错误，省略正文、令牌、下载地址和原始网络报文。默认只在内存中维护当前视图。

| 方法 | 方向 | 首期行为 |
| --- | --- | --- |
| `initialize` | 请求 | 协商版本及能力，返回模拟模式、可读范围和是否允许发送 |
| `dot/open` | 请求 | 选定房间，返回本次视图的 `view_id`、首屏消息与向前翻页位置 |
| `dot/history` | 请求 | 用户主动翻页，补充旧消息，不触发新消息通知 |
| `dot/snapshot` | 通知 | 首次镜像或重新同步时替换当前视图，携带视图标识、修订号与有序消息 |
| `dot/message` | 通知 | 发送确认后的新增、更新或删除，携带视图标识和消息 ID |
| `dot/state` | 通知 | 传递连接、输入、工作和已读状态，与正文分开 |
| `dot/send` | 请求 | 仅模拟发送。响应表示发送确认，后续 Dot 消息独立到达 |
| `dot/close` | 请求 | 停止订阅，丢弃迟到事件，释放该视图的内存状态 |

以下是合成的消息通知。字段为本机视图所需的投影，保留源消息身份和原始文本。

```json
{
  "jsonrpc": "2.0",
  "method": "dot/message",
  "params": {
    "view_id": "view-1",
    "revision": 2,
    "room_id": "room-demo",
    "op": "upsert",
    "message": {
      "id": "m8",
      "sender": "dot",
      "created_at": "2026-12-18T01:02:08Z",
      "updated_at": "2026-12-18T01:02:08Z",
      "text": "**检查完成**，见附件。",
      "reply_to_id": "m7",
      "reply_root_id": "m7",
      "attachments": [
        { "type": "file", "file_id": "file-demo", "name": "sample.png", "mime_type": "image/png" }
      ]
    }
  }
}
```

### 同步和展示规则

1. **身份。** 真人和 Dot 的源 `role` 都可能为 `user`。根据房间成员和 `account_user_id` 判断发送者。身份未知时不归入本人或 Dot，不触发外发。
2. **同步。** 首屏加载期间暂存实时事件。按账号、房间和消息 ID 合并，依据版本处理编辑与删除。同一版本重放忽略，版本冲突或内容不完整时重新核对房间快照。重连只恢复当前视图所需的内容。若无法与原显示位置衔接，提示有消息缺口，交由用户决定是否继续翻页。切换房间后拒绝旧 `view_id` 的通知。
3. **引用。** 仅在有显式父消息或根消息 ID 时关联。没有引用的消息独立展示，不能根据到达顺序认定为最近请求的终答。发送请求 ID 用于确认本人发出的消息，不能替代回复关系。
4. **发送。** 只接受用户在当前视图明确提交的文本和有序附件。确认丢失时先按原请求 ID 核对，重试沿用同一幂等标识。两次独立提交相同正文各自生成新标识。忽略模型压缩、工具续轮和其他会话事件。
5. **附件。** 首期仅展示描述。后续在权限明确时按需预览，按原顺序保留图文混排和纯图消息。原生文件 ID 与 Bridge 的 `artifact_id` 分开处理，不自动转存 R2。无法显示的附件保留占位。
6. **会话。** 仅当前选定的 Orca 单聊接收该视图事件。推送、翻页和重放只更新界面，不触发模型调用或自动外发。已读沿用原生可见性判断，收到事件或将内容交给 Pi 不等于用户已看到。若无法确认末条消息可见，不主动推进已读位置。

## 路线 B · Orca 原生 Chat 与标准 Codex 协议

让 Orca 的 Codex Provider 直接启动个人编译版。此路径不经过 Pi，不要求 Orca 识别 `dot/*`。房间身份、消息去重、引用关系和发送确认仍按上文的同步规则处理。

```text
Orca 原生 Chat
    ↕ 标准 Codex App Server 协议（stdio）
codex-dot app-server
    ├─ 普通编程会话 → 保留上游 Codex 行为
    └─ 显式选择的 Dot 会话 → 房间消息适配 → 原生 Dot 通信
```

### 已核对的 Orca 行为

2026-12-20 对照本机安装的 `1.4.315` 和上游 [v1.4.316](https://github.com/stablyai/orca/releases/tag/v1.4.316) 启动源码。已核对命令解析与参数处理，尚未替换实际 CLI 或验证 Dot 在原生 Chat 中的显示效果。

- **指定程序。** 在 Settings → Agents → Codex → Command 填写可执行文件的绝对路径，例如 `/Volumes/WorkSSD/projects/my-services/runtime/codex-dot/bin/codex-dot`。Orca 会追加 `app-server`，命令栏无需重复填写。[设置入口](https://github.com/stablyai/orca/blob/v1.4.316/src/renderer/src/components/settings/agents/launch/AgentCatalogRow.tsx#L332-L342) · [启动参数](https://github.com/stablyai/orca/blob/v1.4.316/src/main/codex/structured/launch/codex-structured-launch-resolution.ts#L268-L280)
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
2. 并行打开普通编程会话与 Dot 会话。验证模型发现、新建、恢复、工具审批、取消及关闭，检查两边的消息、账号和数据目录。若模型切换无法安全隔离上下文，只允许新开专用会话。
3. 核对当前房间关闭后订阅确实停止，切回普通模型不会把 Dot 内容带入编程上下文。桌面端和手机端的展示、同步范围及持久化分别验收，首期个人本机范围内不默认启用跨设备同步。
4. 退出实验会话，恢复原 Command、参数、环境及账号选择。新开普通 Codex 会话验证实际程序路径、模型列表与恢复能力。实验线程留在隔离环境，不交给官方版自动恢复。

优先实现路线 A。路线 B 的试验不阻塞 A，当前不切换任何默认入口。

## 与现有 Bridge 的关系

[PI-6 单收件箱](pi-6-messages.md)继续处理通过 Bridge 投递的异步消息和主动推送。Dot 原生房间使用独立的消息 ID 和同步位置。没有证据表明两条路径能逐条匹配，不能跨源按文本去重，也不把原生房间的已读位置写入 Bridge ACK。

同一次用户提交只走明确选择的一条路径。原生视图断开时显示连接状态，不自动向 Bridge 补发。停用路线 A 时关闭专属进程并恢复原有 Pi 路由，停用路线 B 时恢复 Orca 的 Codex 启动设置。两者均无需迁移 Bridge 数据库、切换生产服务或更改 Dot 工具。

## 合规风险评估

**按操作目的和数据流判断风险。** 用户主动打开房间，客户端自动排版、收取当前房间推送、处理重连，这些行为服务于同一次交互。用 JSON-RPC 在本机进程间传递消息，不足以单独判定为违规提取。判断还要看访问权限、请求由谁触发、关闭视图后是否继续运行，以及数据是否被持久化或提供给其他用途。

以下按个人自用、不分发、单账号的场景评估。风险等级是本方案的工程判断。真实房间的访问授权单独列出，适用于所有联网功能。

| 场景 | 评估 | 判断依据与范围 |
| --- | --- | --- |
| 修改开源展示层、本机编译、合成数据测试 | 低，源码许可明确 | 不访问在线房间，保留原许可声明 |
| 将已获准显示的消息交给本机 Orca 渲染 | 较低，限当前交互 | 同一用户、同一会话、按需展示。首期验证 Orca 实际落盘和模型上下文行为 |
| 本人发消息、查看当前房间推送、翻页或打开附件 | 属于交互式客户端用途，具体接入授权待核实 | 沿用原生权限和用户操作，程序自动完成传输本身不构成批量归档 |
| 关闭界面后继续监听、自动答复或执行任务 | 需另行评估，超出本方案 | 需区分用户授权的后台任务与其他主体触发的请求，核对所用能力允许的范围 |
| 自动遍历历史、批量下载附件、建立独立消息档案 | 提取风险高，排除 | 目的和保留范围超出当次交互，涉及服务条款的数据提取限制 |
| 把个人订阅转换成通用模型接口、共享给其他用户 | 排除 | 第三方 ChatGPT 订阅授权明确限制通用 API 转供和代他人调用 |

### 依据和仍需确认的事项

**源码许可。** 该版本的 [LICENSE](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/LICENSE) 和 [NOTICE](https://github.com/openai/codex/blob/rust-v0.179.0-alpha.5.1/NOTICE) 支持基于 Apache 2.0 授权代码做个人修改和本机编译。保留原许可和声明。如将来分发，另核对修改标注、第三方依赖及商标要求。

**官方客户端集成。** [Codex App Server 文档](https://developers.openai.com/codex/app-server/)明确支持自建客户端使用公开协议处理会话历史和流式事件。本方案借用这种分工。当前版本的 Dot 房间独立于编程线程，前文的 `dot/*` 方法由本方案提出，未在对应版本的官方 App Server 协议中找到。

**自动化与提取。** [个人服务条款](https://openai.com/policies/terms-of-use/)限制自动或程序化提取数据及输出，条文没有把限制限定在全量或批量操作。另一方面，[Sign in with ChatGPT 条款第 3.1 节](https://openai.com/policies/sign-in-with-chatgpt-terms/)在适用的订阅授权范围内允许用户本人操作及明确授权的自动化，后台使用要求事先取得明确同意。程序参与传输、用户同意后台任务和某项服务允许被访问，是三个需要分别判断的问题。

**真实房间访问。** 本方案计划复用个人编译版 Codex 自身的登录流程。若另行注册第三方应用，其[订阅使用授权](https://developers.openai.com/siwc/token-sharing-open-source/)限于符合条件的请求，不授予 ChatGPT 会话访问权。不能直接据此认定修改版前端已获 Dot 房间访问授权，也不能据此断定仅更换本机展示方式必然违规。尚待确认的是具体账号和适用协议是否允许将原生房间消息交由个人编译版的另一前端展示。

## 实施顺序与验收

| 阶段 | 验收条件 |
| --- | --- |
| 1 · A1 离线镜像 | 用合成数据验证原始 Markdown、同文不同 ID、相同事件重放、编辑、删除、引用、纯图及混排。输出不依赖终端宽度 |
| 2 · A2 本机协议与 Orca 展示 | 模拟首屏与推送交错、断线缺口、跨房间迟到、发送确认丢失。验证不主动遍历历史、不批量下载、关闭后停止收取。原有 Bridge 路径零额外投递、零额外 ACK |
| 3 · 展示边界验证 | 用合成标记核对 Orca 会话记录、Pi 上下文和诊断日志。若展示操作会把原文长期存入会话、同步到其他设备或交给其他模型，先调整展示方式或重新评估，不能沿用仅本机展示的风险判断 |
| 4 · 个人交互验证 | 核对实际账号、登录方式和 Dot 房间的适用授权。范围明确后，由本人打开单个房间，验证首屏、收发、按需翻页和单个附件预览。未确认部分继续使用模拟数据 |
| 5 · 多客户端共存 | 按下表验证本机隔离和同账号多端行为。缺少实测的能力标为待验证 |

### 多客户端共存验证计划

前两项使用临时目录和合成数据，可在阶段 2 执行。真实账号项在阶段 4 通过后进行。保留 ChatGPT 桌面端与 Orca 原有 Codex 会话，使用本人选定的测试房间和可辨识的测试消息。记录客户端版本、事件顺序、消息 ID 对应关系和计数，不记录凭据、正文或附件地址。

| 场景 | 操作与通过条件 |
| --- | --- |
| 原版与个人版并行 | 分别启动两个版本，交换启动顺序，核对可执行文件、实际配置、打开的数据库和通信端点。分别退出、重启实验端，官方会话与 Orca 现有 Provider 仍能使用 |
| 升级、崩溃与回退 | 在临时环境中模拟一端升级、子进程中断和插件重载。确认无残留订阅或重复进程，另一端可继续工作，回退不读取其他版本的数据目录 |
| 同账号双端在线 | ChatGPT 与实验端先后打开同一房间，再交换顺序。两端分别发一条消息，核对两端均可见且每端每个 ID 只显示一次。若新连接挤掉旧连接，记录为不支持同时在线，停止自动重连竞争 |
| 主动推送与重放 | 两端同时观察一次主动推送，再断开实验端并重连。检查缺口可恢复或明确提示。同一 ID 不重复展示，不同 ID 的同文消息各保留一条，Bridge 不产生额外投递或 ACK |
| 已读与输入 | 分别在前台、后台、滚离末条和关闭视图时接收消息。区分另一端产生的已读同步和本端发出的上报。仅本端实际查看末条后推进已读，仅用户输入时产生输入状态，离开后状态可消退 |
| 凭据与账号切换 | 观察正常登录续期，切换或退出实验账号时检查官方端状态。若登录失效或身份变化，立即停止旧房间收发，清空视图并要求重新选择。不得将旧事件投递给新账号 |

若出现跨目录写入、账号串用、重复外发或影响官方客户端，关闭实验入口，保留原有 Bridge 路由。对确认结果未知的发送先核对原消息，禁止切回 Bridge 后自动补发。

优先关注上游是否新增正式 Dot App Server 方法。若有，先对照上述用例验证能否替换本机扩展。评估期间不提取或转交账号凭据，不修改登录组件，不向其他程序提供通用订阅代理。
