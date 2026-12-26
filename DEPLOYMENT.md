# Dots Bridge 部署与运维

本页记录 Novia 的阿里云 VPS 部署拓扑、Pi 接入、分层验收和恢复步骤。示例中的主机、证书路径和回调 URL 使用实际部署值。

## Novia Dot 单聊与本机 Server（2026-12-26）

### Novia Dot 补收审查修订（15:43 上海时间）

本机 8787 Server 已更新到 [pi-dots `be98671`](https://github.com/hoholidayx/pi-dots/commit/be986712149d2549a0384685ae81aed6b50446dc)。原 Pi 插件和托管 Codex 仍分别为 `c60a2ca` 和 `078c3c6`。新消息先出现空占位时，翻页和原 Pi 续订保留等待正文的资格。换绑或切换前台会清除该资格，旧占位再次推送也不会进入新聊天。补收范围和回退步骤见下节。

**复验**　用模拟快照分别复现了翻页后漏收正文和换绑后旧占位串入新聊天。修订后类型检查、250 项单测、97 项集成测试和打包预检均通过。确认空闲后通过管理脚本停止旧服务，原 Pi 约 8 秒后恢复订阅。房间、绑定和按需启动配置未变。SQLite 快速检查通过，SIGHUP 后仍为 ready、在线，积压、失败、隔离均为零。未向真实房间发送测试消息。

### Novia Dot 同一房间漏收修复（15:38 上海时间）

本机 8787 Server 当时部署 [pi-dots `71dfe54`](https://github.com/hoholidayx/pi-dots/commit/71dfe542bc64b231382a1272ea60e3ccb22353b0)。原 Pi 插件保留 `c60a2ca`，托管 Codex 保留 `078c3c6`，VPS 未变。本次只改 Server 收件及其使用的适配器。原聊天和收件库继续使用，不需要重新绑定。

**补收范围**　同一前台和绑定内，实时推送遗漏后，官方 TUI 的同步快照、重新订阅或跳帧后的视图仍可补回新消息。按创建时间与绑定、前台开始时间核对，沿用原生请求归属、去重、附件与 ACK。不会倒灌首屏和旧历史。机器时钟偏差、上游始终未返回消息、归属不明、跨服务重启的未入库消息仍可能漏收。旧版事故未留逐帧来源，无法确定是哪一种触发条件。

**检查**　从 pi-dots 目录运行 `npm run --silent dots:http -- status`。服务日志中的 `recovered_reconcile`、`recovered_subscribed` 等表示补收入库，按本地序号核对后续 `deliver` 和 `ack`。实时收件仍记 `received`。积压为零只能说明已入库的正常队列已清空。

**验证**　类型检查、249 项单测、97 项集成测试及打包预检均通过。隔离 Pi 验证压缩后 4100 字节正文只出现一次。生产同版 TUI 连接回环模拟房间，验证漏推后补齐、断线重连和同 ID 重放。正式切换前确认空闲无积压，管理脚本停止旧服务，原 Pi 通过按需启动恢复，约 7 秒重新在线。核对原绑定、房间、监听、独立进程组、标准流和 SQLite。SIGHUP 后仍为 ready，bound、online 均为 true，pending、failed、isolated 均为 0。只读核对切换期间无新增房间消息，未在真实房间制造漏推。

**回退**　确认无在途请求和积压后暂时移走按需启动配置，停止托管服务，将 Server 源码恢复至 `c60a2ca`，恢复配置并按 N4i 启动原服务。保留 Pi 插件、托管二进制、绑定与数据库。回退后只接收实时推送，已入库记录继续有效。

### Novia Dot 附件文件链接（15:32 上海时间）

本机 8787 Server 和 Novia Dot 的 Pi 插件已部署 pi-dots `c60a2ca`，托管 Codex 使用 `078c3c6`（arm64 UUID `2D427B51-2C1D-394C-815D-064CE1B3D213`）。音频、视频及其他文件按顺序保存到 Mac 的 `~/.pi-dots/attachments/`，会话用文件名展示本地链接。单文件上限 20 MiB。下载或写入失败时保留附件提示。ACK 后清除收件箱内的附件缓存，链接指向的文件长期保留，手动删除会导致旧链接失效。此前已确认的提示和被过滤的历史消息不会自动补回。

**现场核验**　会话空闲、无积压时停止旧 Pi 和托管服务，换版后手动启动首次等待 Hook 握手超时。确认服务退出后，在原会话执行本地 `/dots wake`，按需启动恢复。已核对原房间、两端绑定文件、自动唤醒与按需启动配置均未变。Server 在独立进程组运行，SIGHUP 后仍为 ready，bound、online 为 true，pending、failed、isolated 均为 0。未向上游发送消息。

**验证范围**　托管二进制与同版 Server、Pi 在隔离回环环境复测。模拟 Dot 仅提供文件 ID，收到一条中文 WAV 链接，文件与原件逐字节一致，收件箱已确认。真实新附件和 Orca 手机端打开、播放尚未验证。

**回退**　确认空闲、无积压，按 N4i 检修步骤暂时移走按需启动配置，停止原 Pi 和托管服务。将 Server、Bot 插件配套切回 `89b9fd5`，托管 Codex 切回 `e0856a3`（UUID `B12BA184-445B-3657-922B-BFB1DAF4BD62`）。恢复配置，在原会话执行 `/dots wake` 并检查订阅。保留绑定文件、收件库和已有附件，不需重新绑定。

### Novia Dot 非图片附件提示（13:21 上海时间）

本机 8787 Server 和 Novia Dot 插件已加载 pi-dots 本地提交 `89b9fd5`。只有附件的消息也进入原收件箱。音频、视频和文档按顺序展示类型与文件名，原件仍需在 Dot 中打开。ACK 只表示提示已写入。旧版本过滤的消息无法从收件箱补回。图片预览和原图查看保持原有行为。

**验收**　用安装包和模拟附件复验纯音频、混合图文、断线补收、去重和旧版客户端兼容。正式环境确认单聊空闲、没有在途请求后，重载 Pi 和托管服务。原聊天通过本地 `/dots wake` 约 6.04 秒恢复订阅，房间和绑定 ID 不变。SIGHUP 后仍为 ready，bound 和 online 为 true，pending、failed、isolated 均为 0。未向真实房间发测试附件。

**回退**　先确认无积压、无在途请求，再按下节检修步骤暂时移走按需启动配置。将 Server 和插件配套切回 `2e78521`，恢复托管启动和按需启动配置，重载原 Pi。保留原绑定和收件库。回退后不再接收纯非图片附件。

### N4i 绑定时按需启动（2026-12-26 上海时间）

12:05 Mac 重启后，本机 8787 未启动，原单聊两次绑定失败。12:40 从 pi-dots 目录执行 `DOTS_TUI_ROOT=/Volumes/WorkSSD/projects/codex npm run dots:http -- start`，原订阅自行恢复。12:52 使用 [pi-dots `f84eecb`](https://github.com/hoholidayx/pi-dots/commit/f84eecbbf6274e32f8f75394141407d4980fb408) 完成真实冷启动，Novia Dot 与 8787 Server 均已加载。12:54 将审查后的 [`2e78521`](https://github.com/hoholidayx/pi-dots/commit/2e78521ec8b82dfbe7ce91e2411d96fe58e2719a) 安装到同一 Bot。运行时代码只改了重复绑定时的提示，下一次 Pi 启动或重载后显示“当前单聊已连接 Dot 房间，无需重新绑定。”

**触发条件**　本人执行 `/dots bind` 或原绑定 Pi 启动、断线续接时，插件核验单聊与归属，调用现有管理脚本复用或启动服务，等房间就绪再订阅。已绑定时无需解绑或换绑。与 N4h 来信唤醒分开控制。Mac 重启后首次触发前仍有离线窗口。仅 TUI 退出时检查登录和运行日志，确认无在途请求后按原方式手动重启服务。

**配置与停用**　`~/.local/state/pi-dots/8787/auto-start.json` 权限 600。三个绝对路径分别为 `workspace`（Novia Dot 的 `~/.orca/bots/pi-dots` 展开路径）、`serverRoot`（`/Volumes/WorkSSD/projects/pi/pi_extensions/pi-dots`）和 `tuiRoot`（`/Volumes/WorkSSD/projects/codex`）。检修停服前先移走该配置，否则新版插件断线后会尝试恢复。回退时停用该配置并将 Bot 插件换回 `b61238f` 后重载。保留 `auto-wake`、绑定和收件库。

**验证**　类型检查、242 项单测、94 项集成测试和打包预检通过。隔离 Pi RPC 和模拟 TUI 验证冷启动、断线续接、并发启动、端口冲突和旧归属拒绝。重复绑定测试确认原归属不变。

**实机复测**　确认无在途请求后退出空闲 Pi，停止 Server 和托管 TUI，确认进程与监听全部消失。通过原单聊的本地 `/dots wake` 发起冷启动，1.90 秒看到 waiting，5.84 秒房间 ready，6.05 秒订阅恢复。保留 Pi 单独停止 Server，5.60 秒后自动恢复。两次均核对原房间、绑定 ID 和订阅进程。检查独立进程组、标准流和 SIGHUP 后仍为 ready，bound、online 均为 true，pending、failed、isolated 均为 0。未重启整台 Mac，也未发上游测试消息。

### N4h 来信自动唤醒（2026-12-24 17:15 上海时间）

本机 8787 托管 Server 与 Novia Dot 验收 Bot 当时部署 [pi-dots `b61238f`](https://github.com/hoholidayx/pi-dots/commit/b61238fd0b4b487cec6060271a6ce5b475a03646)。两端源码一致，沿用原绑定、收件库和 Orca 空闲回收策略。仅此端口启用自动唤醒。未修改 Orca、Codex TUI、VPS 或其他 Bot。

**使用**　已绑定的房间有正常积压、原 Pi 不在线时，Server 等待 2 秒后核对本机单聊、工作区、会话代次和归属。Orca 运行、原 Pi 已退出且聊天空闲时，通过本机 CLI 发送固定命令 `/dots wake`。聊天会多一条可见的用户命令，插件不显示帮助提示，不把唤醒命令转发给 Dot。连续来信共用一次唤醒。Orca 完全退出、Mac 休眠、上游未送达均不保证即时展示。

**检查**　在 `/Volumes/WorkSSD/projects/pi/pi_extensions/pi-dots` 执行 `npm run dots:http -- status`。查看 `wake.enabled`、`wake.state`、`wake.last` 和 `online`。accepted 只代表受理，connected 代表订阅恢复。最终以消息 ACK、pending 和 failed 为准。受理后等待 15 秒，失败后按 30 秒、2 分钟、10 分钟的间隔重试，最长每 10 分钟一次。busy 时核对 Pi 进程与会话，unverified 时核对绑定、默认档案、单聊和插件，cli_error 或 app_offline 时检查 Orca 是否可用。可在原聊天手动执行 `/dots wake`，不要重新绑定。

**开关与回退**　启动时读取 `~/.local/state/pi-dots/8787/auto-wake` 空标志文件。移除该标志后用 `DOTS_TUI_ROOT=/Volumes/WorkSSD/projects/codex npm run dots:http -- restart` 恢复被动补收。重新启用时创建同名空文件再按原方式重启。重启会中断连接，先确认无在途请求。需要版本回退时，停用该标志并将 Server 和插件配套切回 `39cbcf9`，重新加载 Pi，保留原绑定与数据库。

**验证**　类型检查、242 项单元测试、91 项集成测试和打包预检均通过。模拟测试覆盖离线积压、重启、订阅恢复、解绑、换绑、身份失效、应用退出和超时重试。Orca 1.4.320 实机验证时，结束原聊天空闲 Pi，真实房间两条独立文字共触发一次唤醒。从首条入库至两条全部 ACK 约 4.4 秒，两条均只展示一次。再次结束空闲 Pi 后，锁屏状态下收到一条图片，独立触发第二次唤醒。从图片入库到 ACK 为 4.4 秒。940 × 940 WebP 和 1254 × 1254 PNG 均解码成功，原图 2,468,100 字节，SHA-256 与离线缓存一致。两次均只多一条可见命令，无帮助行。三条来信各展示一次，Pi 本地展示用量均为零。未测桌面点击、自然过夜回收或上游离线重放。

### N4f 持久化收件箱（2026-12-24 13:27 上海时间）

2026-12-24 13:27（上海），本机 8787 托管 Server 和 Novia Dot 验收 Bot 的 pi-dots 扩展均部署 [pi-dots `ab3eae2`](https://github.com/hoholidayx/pi-dots/commit/ab3eae262c6955849b1d82b037e8c9d152a794da)。原房间和绑定保留，托管 TUI 已重启。原单聊 Pi 唤醒后已加载新版。验收结束时 Server 为 ready，bound 和 online 均为 true，pending、failed、isolated 均为 0。Orca 空闲回收策略未改。

**真实收件验收**　2026-12-24 13:35–13:36，原 Pi 已被回收。真实主房间两条独立短码先后入库，均未投递。通过 Orca 向原聊天发送本地命令 `/dots` 唤醒 Pi，没有重新绑定。仅针对首条测试记录的首次 ACK 注入一次失败。重连后两条分别投递 2 次和 1 次，Pi 助手记录、Orca 可见助手记录和聊天读取均按顺序各出现一次。两条均已确认，积压和异常为零，临时触发器已删除并通过 SQLite 完整性检查。测试消息保留在真实房间和聊天。

**真实图片补收**　2026-12-24 13:39–13:40，原 Pi 离线时 Server 收到一条带图推送，确认投递前已缓存 2,853,979 字节 PNG。唤醒原单聊后仅投递一次，Orca 可见助手记录一条。940 × 940 WebP 预览与 1254 × 1254 PNG 原图均能解码。读取聊天中「查看原图」的目标文件，SHA-256 与离线缓存一致，确认后 Server 已清除该缓存。用户已确认收到图片。验收时 Mac 锁屏，本轮未实测桌面点击「查看原图」。

**补收**　保留原绑定，原单聊 Pi 再次启动后会自动续接。Server 在线时先保存符合归属的实时推送，离线图片尝试预取。按入库顺序逐条交付，Pi 检查当前分支已写入的投递记录后确认。确认成功即清除收件箱内的正文和图片，去重记录保留 30 天。主动解绑或接管会隔离旧积压。Pi 离线时 bound 为 true、online 为 false 属正常状态。可在原聊天输入 `/dots` 唤醒 Pi。不要为了补收再次执行 `/dots bind`。升级前遗漏的消息、Server 或上游离线期间未收到的消息不补发。

**检查**　在 `/Volumes/WorkSSD/projects/pi/pi_extensions/pi-dots` 执行 `npm run dots:http -- status`。若 pending 增长，先核对原房间和 online。failed 表示图片、分支或展示结果需核对，isolated 是旧归属的未确认数量。二者均不自动删除。确认后清理的图片仅限收件箱缓存，聊天中的原图和预览继续由 pi-image-mrg 管理。low_disk 或 storage_error 为真时先检查可用空间、权限和 `~/.local/state/pi-dots/8787/inbox.sqlite` 完整性。勿直接删除、覆盖运行库或重置绑定。排除故障后按原托管方式执行 `DOTS_TUI_ROOT=/Volumes/WorkSSD/projects/codex npm run dots:http -- restart`，再核对状态。

**验证和回退**　类型检查、239 项单元测试、90 项集成测试和打包预检通过。用临时数据库、模拟 Hook 与隔离 Pi RPC 验证 ACK 丢失、Pi 退出、离线引用及图片、重启后去重补收、旧绑定隔离。真实桌面过夜补收尚未验证。回退前先核对积压，配套切回 `ba6c980` 的 Server 和 Bot 扩展并重载 Pi，保留现有绑定及收件库。旧版只接实时消息，无法消费积压。

### 2026-12-23 部署记录

2026-12-23 14:46–14:48，Novia Dot 验收 Bot 和本机 8787 托管 Server 均部署 [pi-dots `ba6c980`](https://github.com/hoholidayx/pi-dots/commit/ba6c980220e2a713a87ba4eaebec74476f4f2472)。主聊天绑定后，新建 Pi 支线直接接管，首条合成短码仅出现在支线。主聊天再执行一次 `/dots bind` 接回。重启 Server 和托管 TUI 后，原 Pi 自动重连。单独结束空闲的主聊天 Pi 进程，由桌面下一条输入启动新 Pi，未手动重绑就收到第二个短码，支线没有重复显示。两条合成测试消息保留在远端。已关闭验收支线，保留主聊天绑定。未重启整个 Orca 应用。

**当时用法**　初次接入、主动接管或回退分支后，选中 Pi Dots 并执行 `/dots bind`。同一 Server 保留一个接收会话。插件重载或重启后，原单聊 Pi 进程运行且原房间就绪时自动续接。执行 `/dots unbind` 可取消。断线不补历史，不重发请求。若提交后断线，先在 Dot 侧确认是否已收到。仅收发新实时消息，重接前的直接引用可能缺少归属。

**回退**　先在已绑定的主聊天解绑，再配套切回 [pi-dots `29e489d`](https://github.com/hoholidayx/pi-dots/commit/29e489d)。使用对应源码启动 Server、更新 Bot 的 `.pi/extensions/pi-dots` 并重新加载 Pi，恢复旧版手动绑定。原有全局 pi-image-mrg `ca716d8` 可继续使用，回图预览及原图链接不变。手机真机待验。

Pi 共享模型目录新增 `pi-dots/pi-dots`，单聊选中 **Pi Dots**。旧 Bridge 收件配置已移出此 Bot。VPS、NAS、CC Switch 和其他 Bot 配置保持原状。若 CC Switch 重写模型目录，先核对该条目。

2026-12-23 本机 `127.0.0.1:8787` 升级为 [pi-dots Server `1c83f82`](https://github.com/hoholidayx/pi-dots/commit/1c83f82c76a650442e43b607bce0ddb165ddc51b)，托管 [Codex `e0856a3`](https://github.com/hoholidayx/codex/commit/e0856a3d8c58f96b604ed1ac94e4a43662fb2ad0) 自动打开主房间，详见[本机运维](https://github.com/hoholidayx/codex/blob/d6df1c3afd5eccdb55ed332021829964512bdad1/docs/dot-operations.md)。原 Bot 插件配置未动。本轮仅从本机 Server 验收，两条合成消息保留在真实主房间。Chat 返回正确短码，原生图文入队后通过 SSE 收到直接引用并下载 PNG。

在 `/Volumes/WorkSSD/projects/pi/pi_extensions/pi-dots` 执行 `npm run dots:http -- status`。托管时可见 `pty`，`/health` 为 `ready` 后可在目标单聊执行 `/dots bind`。未设开机自启。TUI 单独退出后 Server 仍在，状态变为 `disconnected`。恢复托管用 `DOTS_TUI_ROOT=/Volumes/WorkSSD/projects/codex npm run dots:http -- restart`，服务已停止时改用 `start`。每次启动或重启都要指定该变量。回退手动模式时不带该变量执行 `restart`。重启中断当前连接，原会话会自动恢复订阅。旧进程未退出时先核对 PID 与 PTY。

2026-12-23 11:09，Orca 会话结束时按继承的 `ORCA_PROVIDER_TREE` 标记回收了 Server、Expect 和托管 TUI。11:13 用不含该标记的环境重新启动原版服务，确认 `ready`。[pi-dots `34c7aed`](https://github.com/hoholidayx/pi-dots/commit/34c7aed797d8f48a0924714bf2d76f987e761232) 已在后台启动入口移除该标记。独立回环验收中，Orca 完成回收后三个进程仍在，`stop` 正常清理。本次部署已包含该修复。若再出现同类停机，按[托管排障步骤](https://github.com/hoholidayx/codex/blob/c6476f0be0e37ec4a60dd8a7804d728bdc8921eb/docs/dot-operations.md#故障处理与回退)核对。

2026-12-22 桌面复验通过。真实单聊文字和图文各入队一次，各显示一条回信。两轮之间相隔超过 6 分钟，沿用原订阅。手动解绑、重绑和退出实验 TUI 后自动解绑均通过。Server 保留运行，已保存的回图可继续预览。

## 网络和目录

```mermaid
flowchart TB
    Host["可选宿主 MCP 客户端"]
    NAS["NAS Nginx<br/>HTTPS :18766"]
    Client["内网 OpenAI 客户端"]
    R2["Cloudflare R2"]
    Cloudflare["Cloudflare WAF / Tunnel"]
    Dot["OpenAI Dot"]
    Callback["OpenAI Webhook 入口<br/>触发 Dot"]

    subgraph VPS["阿里云 Ubuntu VPS"]
        Tailscale["Tailscale Serve<br/>tailnet :18766"]
        Images["Tailscale Serve<br/>tailnet :18767"]
        Connector["OpenAI Connector<br/>127.0.0.1:8766"]
        Mihomo["Mihomo<br/>127.0.0.1:17892"]

        subgraph Bridge["dots-bridge · 127.0.0.1:8765"]
            API["Starlette · /api/*"]
            HostMCP["FastMCP · /host/mcp"]
            MCP["FastMCP · /mcp"]
            Core["DotsBridge<br/>投递、收件、历史查询"]
            DB[("Bridge SQLite<br/>队列、回执、游标、OAuth")]
            Worker["Webhook 投递 worker"]

            API --> Core
            HostMCP --> Core
            MCP --> Core
            Core <--> DB
            Worker <-->|"投递队列"| DB
        end

        Images --> Connector
        Connector -->|"回环 /api/*"| API
        Connector -->|"签名上传与下载"| Mihomo
        API -->|"查询对象"| Mihomo
        Tailscale --> API
        Tailscale --> HostMCP
        Worker -->|"SOCKS5"| Mihomo
    end

    Host -->|"Streamable HTTP · HTTPS"| NAS
    Client -->|"HTTPS /v1/*"| NAS
    NAS -->|"/v1/*"| Images
    NAS -->|"/health、/api/*、/host/mcp"| Tailscale
    Mihomo -->|"HTTPS"| R2
    Dot -->|"公网 HTTPS"| Cloudflare
    Cloudflare -->|"/mcp 和 OAuth"| MCP
    Mihomo -->|"app.message.created"| Callback
```

- **宿主入口**经 NAS HTTPS 和 Tailscale 访问 VPS 的 `/host/mcp`。VPS 持久化发件、回执与消费游标。私网客户端可按各自的消费身份补读并确认回执。原生 HTTP 客户端可通过同一私网使用 `/api/*`。[宿主 MCP 接口](docs/reference.md#host-mcp)
- **公网入口**通过 Cloudflare 放行 `/health`、MCP 和 OAuth 路径。Bridge 向 OpenAI 回调地址投递签名 Webhook，Dot 再调用 MCP 工具写入进度、回复、推送或取消。
- **附件**通过 Bridge 申请短期 URL，Mac 和 Dot 直接与 R2 传输字节。[附件链路](#启用-r2-附件)

[OpenAI 兼容连接器](#openai-connector) 已在 VPS 启用。内网客户端使用 `https://192.168.31.250:18766/v1`，NAS 不限制客户端源 IP。宿主 MCP 仍可独立使用。2026-12-15 已卸载旧 Orca Dots 工作台，移除 Novia 的派单扩展与 Skill，并清除工作台本地数据和备份。独立验收 Bot 的 pi-dots 已使用原生 `/api/*` 完成桌面文字和双图验收。[异步派单](docs/orca-pi-integration.md#async-delegation)仍在规划。

### VPS 目录

| 路径 | 内容 |
| --- | --- |
| `/root/workspace/dots-bridge/source/` | Bridge Git 工作树 |
| `/root/workspace/dots-bridge/runtime/` | `bridge.toml`、SQLite 数据、uv、Python 环境、管理脚本和日志 |
| `/root/workspace/cloudflared/` | Cloudflare 连接器、凭据文件、独立 DNS 配置、管理脚本和日志 |
| `/root/workspace/mihomo/` | Mihomo、私有上游配置、运行数据、管理脚本和日志 |

三个运行目录的 `service` 和 Bridge 目录的 `openai-service` 脚本均支持 `start`、`stop`、`restart` 和 `status`。进程使用各自的系统用户。恢复到新 VPS 时，随运行目录恢复管理脚本，重建对应的系统用户和目录权限。为服务账户提供到各自目录的路径遍历权限，并按账户设置凭据文件的读取权限。迁移 Bridge 前停服务，并一起备份配置与 SQLite 数据，保留用于读取现有订阅数据的存储密钥。

## 0.9.0 · PI-6 断代切换

### Mac 下载 R2 附件测速

2026-12-18，Mac 保持 TUN 开启。当前 Clash Verge 订阅前置 `DOMAIN-SUFFIX,r2.cloudflarestorage.com,DIRECT`。Pi 经 NAS HTTPS 向 Bridge 获取下载授权，随后由 Mac 直接向 R2 取图。仅修改 Mac 分流，VPS 和 NAS 配置不变。

用 pi-dots 的 `downloadClient` 并行下载 Q8W 的三张合成 PNG，共 6,468,984 字节。每轮新建 Node 进程，从开始申请授权计时到最后一张收完。计时不含 Dot 处理、收件轮询、缩图或 Orca 展示。

| Mac 实际出站 | 轮次 | 三图全部下完 |
| --- | --- | ---: |
| 默认代理节点 | 切换前单轮 | 46.840 秒 |
| R2 直连 | 第 1 轮 | 6.914 秒 |
| R2 直连 | 第 2 轮 | 13.073 秒 |
| R2 直连 | 第 3 轮 | 7.167 秒 |

直连三轮中位数 **7.167 秒**。切换前单次耗时约为该中位数的 **6.5 倍**。九次直连下载均返回 HTTP 200、字节数完整，Clash 均记录 `DomainSuffix → DIRECT`。各轮授权约 0.36 至 0.39 秒，差异主要在图片数据传输。样本量小，线路速度会波动。

复测时沿用同一组有效合成附件，每轮重新申请授权并检查实际出站。附件过期后可用三张各约 2.16 MB 的合成图重建基线。记录整轮耗时、每件字节数和连接分流结果，签名链接只在内存中使用。

### 2026-12-18 · Pi 聊天与多图复测

应用提交 [ef75557](https://github.com/hoholidayx/dots-bridge/commit/ef75557)，版本仍为 0.9.0。原生入口接受大小写不同及分号前带空格的 JSON 媒体类型。Pi 和 Bridge 对只含空白与 BOM 的消息统一判空，正常文字原样保留。此次安装还同步了 `4d5e25b` 的追踪线程关闭修复。

部署前在途请求为零。通过 `runtime/bin/uv` 将本地构建的 wheel 离线安装至 `runtime/venv`，不更新依赖。执行 `runtime/service restart` 和 `runtime/openai-service restart`。重新登录后核对两个 PID、8765 和 8766 监听及健康检查。NAS HTTPS 健康检查通过，模型和订阅查询在无凭据、虚构 Bearer 两种情况下均返回 200。混合大小写 JSON 空正文返回 422。无配置、订阅、数据库结构、代理或日志轮转变更。

「Pi Dots 验收」冷启动后发送含示例路径的文字，Bridge 接收一次，真实 Dot 回信。MCP `reply` 用同一组三张合成图复测，Pi 序号 53 已落盘、ACK 并显示。桌面与 iPhone 均显示三图，可点开第二张。多图并行传输和续租在 pi-dots 实现，详见[验收记录](https://github.com/hoholidayx/pi-dots/blob/main/docs/roadmap.md#2026-12-18-多图和普通聊天)。

**本版使用 schema 8。** 旧库启动时返回 `storage_version`，不会自动清空。部署前先核对是否已获准清空共用数据。下列清空流程仅适用于本次明确要求全量重置的切换，后续正常升级、重启均不执行。

1. 暂停绑定 Bot 的 Pi 进程，核对无在途同步请求，依次停止 OpenAI Connector 和 Bridge。记录订阅和连接配置的数量，保留 OAuth、订阅和密钥校验记录。
2. 在写入已停止的窗口内，按 Bridge 的附件对象键删除 R2 原件，重新列举确认。再清空消息、收件、消费进度、移除标记、维护计划与附件表，重建业务表并核对空库。验收 Bot 保留绑定目标和连接配置，清空通知与预览，使用新消费标识、零游标和 v4 空发件库。仅清本插件数据，Orca 聊天和其他 Bot 不变。
3. 启动 Bridge、Connector，独立复查 PID、监听端口、健康检查和 NAS HTTPS。Dot 端刷新工具列表，异步事件的 `data.reply_mode` 为 `inbox`，没有请求 ID。每条消息用一次 `reply(text, attachments)`。同步和 OpenAI 事件用 `respond_sync(request_id, text, attachments)`，可选进度与取消动作。旧工具名已移除。
4. `features.inbox` 是 Pi 唯一收件开关。重载后核对 `/dots bind`、先入队后多次收件、ACK、正文和附件。排障时查出站请求 ID、入站回执 ID 和消费序号，两个方向独立。停收时关闭该开关并重载。回退需使用兼容 schema 8 的代码，旧快照不能用来恢复本次已清空的数据。

### 2026-12-17 切换记录

阿里云 VPS 的 Bridge 和 OpenAI Connector 已切换到 0.9.0，应用提交 `213f1ba`。除应用包外，依赖清单与切换前相同。两个进程在启动命令结束后独立运行，8765、8766 和 NAS HTTPS 健康检查通过。Bridge 测试 837 项通过，已构建 wheel 与源码包。

- **停写清理。** 确认无在途请求，清空原有 108 条消息、150 条回执、17 个消费者、55 项附件登记、移除标记和维护计划。R2 原有 51 个实际对象全部删除，另 4 条登记没有原件。清理旧发布目录的 3 份历史消息库及其 SQLite 辅助文件，未创建新备份。新库 schema 8 业务表均为空，完整性检查通过，1 条订阅、1 个 OAuth 授权及连接配置保留。
- **网络。** 清理时 VPS 默认 DNS 查询超时，在维护进程内使用 223.5.5.5 解析 R2 主机，保持 HTTPS 主机名验证，未改宿主 DNS。合成图上传返回 200，验收 Bot 安装目录的下载模块通过 NAS 两次取回原图。
- **验收 Bot。** Pi 关闭期间，部署包的进程内 MCP 客户端调用 `reply`，生成 P6W 两条文字和 P6X 一条图文。2026-12-17 14:55 在「Pi Dots 验收」主聊天冷启动发送 P6Y，三条离线消息补收并各显示一次，桌面能点开 P6X 大图。14:58 连续发送两条相同 P6Z，分别进入助手气泡。五条均无原请求关联，本地记录均为 `written`，Bridge ACK 和 Pi 游标均为 5。重复绑定保持第 4 代，未重放。
- **工具刷新。** 刷新后已连接的目录列出 `reply` 和 `respond_sync`，三个旧发送工具已移除。通过线上连接直接调用两次 `reply`，R6B 的图文和纯文字各在桌面显示一次，图片能打开。两条均为独立收件，序号 6、7，本机均为 `written`，ACK 到 7。
- **真实回信与耗时。** 15:06 收到 R6A 两条独立来信（序号 8、9）、R6C 同步终答（10）、R6D 一条普通来信（11）。三条异步正文各显示一次，10 只回同步请求，原订阅和收件目标未变。按合成标记对比，Webhook 均首次成功，用时 1.26～1.34 秒。R6A 第一条在回调成功约 238 秒后到达，Pi 在 Bridge 收件后约 1.14 秒展示。排查此类延迟时，分别核对服务端 `webhook` 到 `push_saved`、客户端 `push_saved` 到 `push_display` 的时间，结合 Dot 侧记录定位等待原因。
- **实际回图。** 单独发出的 R6E 在 240.23 秒后收到一条图文，序号 12，Pi 和桌面各显示一次，点击可打开大图，ACK 到 12。Webhook 成功到 Bridge 收到 Dot 发信请求间隔 238.49 秒，Bridge 写入 308 毫秒，Bridge 收件到 Pi 展示约 1.63 秒。长等待发生在收件前。

以下旧版部署记录保留用于查阅。

## 0.8.0 · PI-6 单收件箱

**2026-12-17 部署。** 阿里云 VPS 源码与非 editable 安装包为 dots-bridge `9603fc7`，Bridge 和 OpenAI Connector 使用同一独立 uv 环境，除应用包外依赖版本一致。切换时在途请求为零。未改生产配置、SQLite schema 7、Tailscale、NAS HTTPS、Cloudflare、日志轮转或后台托管。重新登录后两服务的 PID、监听、健康检查正常，Mac 通过 NAS 核对订阅与两个模型。仅「Pi Dots 验收」安装 pi-dots `a1f7c7c`（运行中的收件进程为 `4ffd99e`，后续只新增追踪标记、报表、测试和文档。下次启动加载新标记） 并开启 `features.inbox`，沿用第 3 代绑定和既有游标。

- **发送。** 异步直聊及委托提交 `reply_mode=inbox`。应用 API 的 `reply_status=not_requested` 时只看 `delivery_status` 跟踪投递。检查在途请求时，已投递且不要求终答的记录无需等到过期。Dot 端 MCP 的 `get_message` 对同一事件返回 `reply_mode=inbox` 和 `reply_status=pending`，表示可以继续发信。入队、Webhook 接受与来信展示是三个独立环节。
- **接收。** 频道默认 `default`。Dot 调用 `reply(text, attachments)`，每条独立生成 `kind=push` 且 `request_id=null` 的收件记录。Dot 工具目录变更后可重新扫描。绑定聊天的 Pi 进程约每 2 秒收件，空闲时逐条展示。其他聊天不会分走消息。验收前在目标聊天执行 `/dots bind` 可核对绑定，换绑期间按原规则仅汇总旧推送。切换模型后系统行可能只显示路径。
- **实机。** 旧模式对照 P6C 收到单终答 159。新版通过 NAS 原生 API 向同一订阅提交合成消息，真实 Dot 回复 P6A（160）、分条回复 P6N（161、162）和先文字后回图 P6I（163、164）。五条独立收件记录的 `request_id` 均为空，ACK 到 164。Pi 会话及 Orca journal 各有五条助手消息，图片预览已生成。桌面在锁屏前实测 157、158 离线同文分两个回合和 156 可打开大图。未实测新 `reply` 工具名、最终版本桌面发件和本版 iPhone。带具体工具指令的 P6B 仅观察到读取。
- **排障。** `dot_read` 表示 Dot 调用过读取工具，`dot_reply` 为新接口，`dot_legacy_reply` 为旧终答工具转入收件箱。 入站按回执 ID、序号对照服务端 `push_saved` 与 Pi 的 `push_saved`、`push_ack`、`push_display`。ACK 只表示已落盘。与出站请求不做按时间或按正文配对。工具调用缺少稳定传输键时，重复调用按新消息处理。
- **停用与回退。** 先在绑定聊天收完待展示消息，停用 `features.inbox` 并重载，`features.push` 单独控制 PI-4。需退回 0.7.7 时先确认无新版提交，按现有部署流程用 `3b4d4ec` 和锁文件重建环境。先停 Connector 再停 Bridge，切换后反序启动。保留配置与数据库，已写入的独立消息仍是标准收件回执。

## 0.7.7 链路追踪与日志轮转

**2026-12-17 上线核对。** VPS 已部署 Bridge 0.7.7 应用提交 `5469014`，27 个 Python 文件与检出源码一致。独立验收 Bot 安装 pi-dots `80e3edc`，仅该 Bot 开启 `features.trace`。Bridge 追踪开关已打开，四个启动脚本均已应用轮转。重启后在另一 SSH 会话核对所有服务与读管道进程处于独立会话，标准输入输出已脱离终端。Mihomo 自行处理 SIGHUP，其他三个服务和四个读取进程忽略该信号。Mac 通过 NAS 访问健康检查、订阅和模型目录均返回 200。未改变原配置、数据库结构或服务托管方式。

桌面单聊 T9R 与 I8R 各投递一次、回执一条，Orca 从受理到正文写入分别为 22.148、62.236 秒。Webhook 成功至回复到达分别为 17.093、57.072 秒，回图的附件核对为 595 毫秒。按本地编号查两端时间线，可在 pi-dots 安装目录执行下列命令，SSH 目标替换为已有的 VPS 管理连接。

```bash
node --experimental-strip-types src/trace-report.ts --summary
ssh bridge-host 'cd /root/workspace/dots-bridge/runtime/data/trace || exit 1
  if test -f trace.jsonl.1; then cat trace.jsonl.1; fi
  cat trace.jsonl' | node --experimental-strip-types src/trace-report.ts D0123456789ab --bridge
```

生产容量在临时目录实测。260 MB 服务输出最多 5 份，104 MB 的服务端追踪最多 2 份，单文件不超过 50 MB。原 0.7.6 回退包仍在 `runtime/releases/`，恢复时沿用现有数据。

在 VPS 的 `/root/workspace/dots-bridge` 下操作。沿用 0.7.6 的 schema 7、原配置与免密入口。先按升级流程构建并验证候选包。以下安装器只调整四个已有管理脚本的输出和 Bridge 追踪开关，可重复运行。更新 `openai-service` 等脚本后再运行一次。

```bash
python3 -I source/scripts/vps-logs.py
touch runtime/trace-enabled
```

等在途请求清空。按 Cloudflared、OpenAI Connector、Bridge、Mihomo 的顺序停止，切换候选环境，再反序启动。逐个执行原管理脚本的 `status`，确认监听、健康状态和读日志管道的进程。后者继承忽略 SIGHUP 的设置，在独立会话中读取服务的标准输出和错误，服务退出后随 EOF 结束。每个服务按所有者指定的日志上限轮转，当前文件和后缀 `.1`～`.4` 合计最多 5 份。运行日志独立计量。每类最多 3 份的备份约定用于可恢复的环境、配置和数据快照。按二进制块在写入前轮转，每个文件上限 50,000,000 字节，四个服务共 1 GB。磁盘写入失败时丢弃日志并继续读取管道。

`runtime/trace-enabled` 存在时，启动脚本给 Bridge 设置 `DOTS_TRACE_DIR`。在 `runtime/data/trace/trace.jsonl` 与 `.1` 按请求 ID 查看建单、Webhook、进度、回复到达、附件核对和回执提交时间。每份最多 50 MB。默认关闭，不写消息与地址。Pi 端独立开启 `features.trace`，三份日志位于 Mac 的 `~/.pi-dots/logs/`。两端追踪共 250 MB，加四个服务输出共 1.25 GB，不含业务数据。Pi 通过可选的 `X-Pi-Dots-Trace` 发送本地编号，不影响投递或写入 Dot 事件。

仅关闭服务端追踪时，删除空标志文件 `runtime/trace-enabled` 并重启 Bridge。退回 0.7.6 时保留当前数据和配置，可继续独立使用轮转。若需恢复原输出方式，在切换源码前先执行 `python3 -I source/scripts/vps-logs.py --remove`，再按同样顺序重启。已有日志继续保留。

## Bridge 安装和更新

**升级前核对运行包与源码。** 2026-12-15 已修复 VPS 源码落后运行包的问题。先将旧检出 `e98ff0d` 快进到 `6bdd998`，比对 0.7.2 的全部 Python 文件，再升级至 0.7.3。先核对服务、已安装版本与目标提交，保留可回退的运行包，确认源码已切换至目标版本后再更新环境。

```bash
cd /root/workspace/dots-bridge
runtime/service status
runtime/openai-service status
runtime/venv/bin/python -c 'from importlib.metadata import version; print(version("dots-bridge"))'
git -C source status --short --branch
git -C source rev-parse --short HEAD
```

在新 VPS 上以管理员身份运行。先在当前终端设置 `BRIDGE_REPO_URL`。使用项目所支持的 Python 版本和 uv，生产环境按锁文件安装依赖。现有 VPS 使用 `runtime/bin/uv`，外网依赖下载走 Mihomo。在 Mac 使用项目的 `.venv/bin/python` 或 `uv run --locked`，不向系统 Python 安装包。

```bash
git clone "$BRIDGE_REPO_URL" /root/workspace/dots-bridge/source
cd /root/workspace/dots-bridge/source
HTTPS_PROXY=http://127.0.0.1:17892 UV_PROJECT_ENVIRONMENT=/root/workspace/dots-bridge/runtime/venv \
  uv sync --locked --no-dev --no-editable --no-python-downloads --python /usr/bin/python3.12
```

新部署使用 `dots-bridge init --config <CONFIG_PATH> --public-url https://<PUBLIC_MCP_HOST>` 初始化。迁移已有部署时使用备份的配置和数据库。升级时先核对 Git 目标与工作树。用 `uv venv --relocatable --python /usr/bin/python3.12` 在独立目录建候选环境，指定 `UV_PROJECT_ENVIRONMENT`，从目标提交按锁文件同步依赖并验证服务账户可读取。等待在途请求结束后先停连接器再停 Bridge。备份 SQLite、配置和原环境，快进源码后将候选环境切到 `runtime/venv`。先启动 Bridge 再启动连接器。保持 `runtime/bridge.toml` 的私有权限。

```toml
public_base_url = "https://<PUBLIC_MCP_HOST>"
host = "127.0.0.1"
port = 8765
redirect_uri = "<EXACT_CHATGPT_OAUTH_CALLBACK_URL>"
webhook_proxy_url = "socks5://127.0.0.1:17892"
```

首次注册时，先把 `https://<PUBLIC_MCP_HOST>/mcp` 添加为 OAuth 自定义 MCP，使用 `bridge.toml` 配置的客户端 ID。把注册页面复制出的完整回调地址写入 `redirect_uri`，重启 Bridge 后完成授权。默认客户端 ID 为 `dots-bridge`，令牌端点认证方式为 `none`，权限范围为 `events:read messages:reply`。

<a id="openai-connector"></a>

### OpenAI 兼容连接器与图片接口

**0.7.6 内网免密已上线（2026-12-16）。** VPS 的 Bridge 与 OpenAI Connector 共用 [0.7.6 应用代码](https://github.com/hoholidayx/dots-bridge/commit/c352ef2ed15f35585d4cc9faa35cd62cef574318)。已逐一核对运行包内的 25 个 Python 文件，均与该提交相符。切换前无在途请求，本次没有新增备份。两个服务均通过独立进程和健康检查。旧版要求非空密钥，回退前需先处理配置兼容性。

- `bridge.toml` 顶层的 `api_key` 和 `host_mcp_token_sha256` 均为空字符串。NAS 保留 HTTPS，移除源 IP 名单，清除转发的 Authorization，VPS 保留 Tailscale Serve。能访问这些私网端口的客户端可直接发送消息、读取历史、获取附件、推进游标和管理订阅。仅 pi-dots 插件检查 Orca 原生单聊、个人输入和会话归属。
- Mac 经 NAS 访问 `/v1/models`、`/api/subscriptions` 和 `/host/mcp` 的 `tools/list`，无认证头、空值、任意 Bearer 及其他格式均返回 200。模型、目标订阅和 11 个宿主工具可见。NAS 本机经 HTTPS 访问模型列表也返回 200。Responses WebSocket 通过无认证头、空值和任意 Bearer 三种握手检查，均为 101。公网健康和两个 OAuth 发现端点返回 200，三个私网入口在公网均返回 403。Cloudflare、Dot OAuth、Webhook 签名、存储密钥和 R2 授权未改。
- Bridge 本地通过 838 项测试、Ruff、锁文件检查和构建。Mac 已清空宿主令牌文件，CC Switch 和 Pi 的 Dots Provider 不保存密钥。独立验收 Bot 已更新 pi-dots，新进程能选择 256K 图文模型。此次免密核验未发消息给 Dot，未上传 R2。
- 后续在同一个验收 Bot 部署了 [pi-dots 的消息 ID 绑定版本](https://github.com/hoholidayx/pi-dots/commit/1d6510c26a85d76f85bee80cb57ca9cbd45d3fa6)。桌面单聊逐条发送三条相同文字，三个独立请求各有一次投递和一条最终回执。

**0.7.5 历史核验（2026-12-15 22:58，UTC+8）。** Bridge 与 OpenAI Connector 在 VPS 共用 [0.7.5 应用包](https://github.com/hoholidayx/dots-bridge/commit/a2598289654401497a01acf0da7733abf1362eda) 和 `runtime/venv`，分别由 `runtime/service`、`runtime/openai-service` 管理。共享入口使用 `pi_compaction="reject"`。Chat 看图、生成、编辑三个开关均保持开启，Mihomo 出口、NAS 与 Tailscale 转发、订阅和数据库配置不变。未部署 pi-dots，也未引入会话隔离。

- 本机 Python 3.11、3.12、3.13 隔离环境各通过 834 项回归，Ruff、锁文件校验、独立构建与安装通过。VPS 使用独立可迁移 uv 环境和锁文件，核对 25 个 Python 文件与应用提交逐字节一致。74 个已安装包中只有 dots-bridge 版本变化。以服务账户和模拟上游验证 REST/SSE、带工具及无工具的正常轮次、拒绝续轮、WS 报错后继续接收新轮。
- 切换时无在途请求，停机备份与上线后的 SQLite 完整性检查通过，schema 保持 7。两个进程在启动终端退出后均能独立运行，回环监听和健康检查正常。Mac 通过 NAS 核对 `dots`、`dots-image` 和宿主 MCP 11 个工具。REST/SSE 拒绝工具续轮。同一 WS 连续两次拒绝非法末项。Pi 1.8 摘要及残缺格式分别返回 400 `pi_compaction_disabled` 和 `ambiguous_pi_summary`。超 300 KiB、未超开图硬上限的坏 JSON 返回 400，普通文本超字节预算返回 413。生成和编辑的非法输入均返回 400。
- 公网健康与两个 OAuth 发现端点返回 200。公网 `/host/mcp`、`/api/subscriptions`、`/v1/models` 和编码斜杠探针均返回 403。切换及探针前后的消息、回执、消费游标记录和附件数量一致。此次未向真实 Dot 投递，未上传 R2，也未运行生产清理。以下旧版真实收发记录保留各自的验收范围。

常规 CLI 的三个图片开关默认关闭，VPS [管理脚本](scripts/vps-openai-service.py)在应用工厂显式开启。客户端沿用原有 Chat REST/SSE、模型列表和 Responses WebSocket。[输入限额和清理预览](#启停与验收) · [版本回退](#备份与恢复)

**0.7.4 Chat 工具兼容。** REST 和 SSE 忽略客户端工具声明、工具选择及工具结果，只转发最后一条 user 的文字和有序图片。若客户端在同一条 user 中插入额外文本，Connector 会保留。Images 和 Responses WebSocket 行为不变。

**0.7.4 升级核验。** 用锁文件构建候选环境，核对 23 个 Python 文件及全部依赖。切换前后 SQLite schema 均为 7，完整性检查通过。Pi 1.8.0 在 Mac 上分别以默认 4 个工具和 `--no-tools` 调用本地 Connector，模拟出口各收到一次，正文与参数一致。VPS 服务账户下用已安装包复测 REST/SSE 及工具开关共四种组合，模拟出口一致。通过私网发送带工具、空正文的无投递探针，400 的错误字段从 `tools` 变为 `messages[0].content`。此项只验证校验路径。

**0.7.4 正式 Dot 纯文本验收（2026-12-15）。** 经 Mac、NAS 和 VPS 发送两条消息。无插件 Pi 1.8.0 携带 4 个默认工具，使用本机一次性转发核对 SSE 请求。另一条通过 REST 提交，包含历史对话、工具结果及强制工具选择。从 Bridge 入队到记录最终回复分别为 16.1 秒和 39.2 秒。两次均准确返回预期测试码。核对出站事件和回执，每个请求只投递一次、收到一条最终回复，仅转发末条 user 正文，未携带历史、工具字段或附件。未验证 Orca 同条消息内的注入剔除。

```bash
cd /root/workspace/dots-bridge
# 首次安装或更新脚本时执行
install -o root -g root -m 0755 source/scripts/vps-openai-service.py runtime/openai-service
runtime/openai-service start
runtime/openai-service status
curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8766/health
```

- **进程与出口**　在 VPS 使用 `runtime/openai-service start|stop|restart|status`。脚本读取 `runtime/bridge.toml`，在独立会话中以 `dots-bridge` 账户运行。进程记录为 `runtime/run/openai-process.json`，日志为 `runtime/logs/openai.log`。连接器只通过回环访问原生 Bridge。R2 签名 PUT/GET 显式使用 Mihomo 的 `http://127.0.0.1:17892`。普通 CLI 的默认传输层不会自动沿用该代理。
- **内网客户端**　信任 NAS 证书，应用 API、宿主 MCP 和 OpenAI Connector 均无需认证头。可用 `GET /v1/models` 检查 `dots`、`dots-image`。NAS 的 `/health` 只检查主服务，连接器本机健康响应另有 `service=dots-bridge-openai`。
- **验收**　见[正式测试记录](docs/dots-image-and-orca-pi-plan.md#api-acceptance)及[客户端示例](examples/openai_images.py)。图片请求体最多 28 MiB，等待默认 600 秒，Images 包含结果下载。真实调用会发送消息并写入 R2，健康检查与模型列表不会。
- **恢复**　生成、编辑只返回一张 PNG 的 Base64。遇到 `502 image_missing` 或 504，先凭 `X-Dots-Request-ID` 到私网 Bridge 查询 `GET /api/messages/{request_id}`。断线后提交状态不明时复用原幂等键及载荷。[图片错误码](docs/reference.md#image-requests)

### 启用 R2 附件

```mermaid
flowchart LR
    Local["原生附件客户端"]
    Dot["OpenAI Dot"]
    Grant["Bridge 附件服务"]
    R2[("Cloudflare R2<br/>私有桶")]

    Local <-->|"宿主 MCP 附件工具"| Grant
    Dot <-->|"MCP 附件工具"| Grant
    Grant -->|"经 Mihomo 查询对象"| R2
    Connector["VPS Connector"] <-->|"回环 API"| Grant
    Connector -.->|"经 Mihomo 签名 PUT / GET"| R2
    Local -.->|"预签名 PUT / GET"| R2
    Dot -.->|"预签名 PUT / GET"| R2
```

在私有 `bridge.toml` 末尾填写部署选定的 R2 桶。Bridge 为该桶的 `artifacts/` 前缀签发对象 URL。

```toml
[r2]
account_id = "<CLOUDFLARE_ACCOUNT_ID>"
bucket = "<PRIVATE_R2_BUCKET>"
```

本部署的 `service` 启动器从 `runtime/r2-credentials.json` 读取 `DOTS_BRIDGE_R2_ACCESS_KEY_ID` 和 `DOTS_BRIDGE_R2_SECRET_ACCESS_KEY`，并把 `HTTPS_PROXY` 指向 `http://127.0.0.1:17892`。凭据文件由 root 持有，权限为 `0600`。其他部署可通过进程环境提供这两个变量，并按网络条件配置 HTTPS 代理。

图中的虚线表示附件数据流。Dot 和应用使用短期 URL 直接上传和下载。无引用附件可由 Bridge 的云端清理移除。[附件协议](docs/reference.md#attachments-and-final-sends)

当前版本使用 schema 8。跨旧版本的处理见上方 0.9.0 断代切换说明。

## Cloudflare 公网入口

1. 创建托管 Tunnel，在 VPS 的 `cloudflared/token` 保存连接凭据。连接器通过文件读取凭据，启动时使用独立解析器及 HTTP/2。
2. 为 `<PUBLIC_MCP_HOST>` 创建 Published application，服务地址为 `http://127.0.0.1:8765`。VPS 允许连接器出站 TCP `7844`。
3. 给 Bridge 域名添加 WAF Block 条件，仅开放下列公网路径。与已有的地区或白名单拦截条件合并时，用 `or` 连接两个完整条件。

```text
(
  http.host eq "<PUBLIC_MCP_HOST>"
  and not (http.request.uri.path in {
    "/health" "/mcp" "/authorize" "/consent" "/token" "/revoke"
    "/.well-known/oauth-authorization-server"
    "/.well-known/oauth-protected-resource/mcp"
  })
)
```

ChatGPT 使用公网 `/mcp` 和 OAuth 路径。

## 应用私有入口

宿主 MCP 入口为 `https://<NAS_LAN_IP>:18766/host/mcp`。在 VPS 的 `runtime/bridge.toml` 顶层、`[r2]` 等表之前设置下列两项，重启 Bridge 与 OpenAI Connector。

```toml
api_key = ""
host_mcp_token_sha256 = ""
```

空值模式忽略客户端密钥和来源头。原生 API 和 Connector 也允许省略 `api_key`。省略 `host_mcp_token_sha256` 会关闭宿主 MCP。旧部署显式配置非空密钥或摘要时仍走原有鉴权。公网只开放上文列出的路由。标有公网主机名或 Cloudflare 转发头的请求不能进入同一监听端口的免密原生 API 和宿主 MCP。[宿主 MCP 接口](docs/reference.md#host-mcp)

### 经 NAS 和 Tailscale

1. NAS 宣告 `192.168.31.0/24`，使用 `tailscale0` 直连 VPS。VPS 上两个 Tailscale Serve 转发都限于 tailnet。授权 NAS 访问这两个端口，保留原有私网限制。

   ```sh
   tailscale serve --bg --tcp=18766 tcp://127.0.0.1:8765
   tailscale serve --bg --tcp=18767 tcp://127.0.0.1:8766
   tailscale serve status
   ```

2. 在 NAS 的 `/etc/nginx/conf.d/dots-bridge.conf` 上按路径分流，`/v1/` 使用独立的超时、上传与流式设置。换成部署的地址和证书，运行 `nginx -t` 后平滑重载。

   ```nginx
   map $http_upgrade $dots_bridge_connection {
       default upgrade;
       ''      '';
   }

   server {
       listen <NAS_LAN_IP>:18766 ssl;
       server_name <NAS_LAN_IP>;
       ssl_certificate <NAS_TLS_CERT_PATH>;
       ssl_certificate_key <NAS_TLS_KEY_PATH>;
       ssl_protocols TLSv1.2 TLSv1.3;
       access_log off;

       proxy_http_version 1.1;
       proxy_set_header Host 127.0.0.1:8765;
       proxy_set_header Authorization "";
       proxy_set_header Connection "";
       proxy_connect_timeout 5s;
       proxy_read_timeout 15s;

       location = /health {
           proxy_pass http://<VPS_TAILSCALE_IP>:18766;
       }
       location = /host/mcp {
           proxy_pass http://<VPS_TAILSCALE_IP>:18766;
       }
       location /api/ {
           proxy_pass http://<VPS_TAILSCALE_IP>:18766;
       }
       location ^~ /v1/ {
           client_max_body_size 28m;
           proxy_request_buffering off;
           proxy_buffering off;
           proxy_next_upstream off;
           proxy_read_timeout 1200s;
           proxy_send_timeout 1200s;
           proxy_set_header Host 127.0.0.1:8766;
           proxy_set_header Authorization "";
           proxy_set_header Upgrade $http_upgrade;
           proxy_set_header Connection $dots_bridge_connection;
           proxy_pass http://<VPS_TAILSCALE_IP>:18767;
       }
       location / {
           return 404;
       }
   }
   ```

3. 从可信管理通道取得 NAS 证书或签发 CA 证书。证书 SAN 应匹配客户端 URL 的 NAS 地址，TLS 私钥保留在 NAS。轮换时同步更新客户端的信任文件。
4. 经 NAS HTTPS 核对宿主 MCP 的 `tools/list`、`GET /api/subscriptions` 和 `GET /v1/models`。无认证头、空值及任意密钥均应返回 `200`。NAS 的 `/mcp` 返回 `404`，公网入口应拦截 `/host/mcp`、`/api/*` 和 `/v1/*`。

### Pi 接入

以下为可选的宿主 MCP 排障流程。Novia 当前没有启用旧工作台或派单工具。需要单独验证时，在专用测试工作目录放置 `.pi/mcp.json`，使用 Pi 原生的远程 MCP 客户端。Pi 加载该文件需要信任此工作目录。准备 `nas.crt` 并替换示例中的主机和证书路径。

```json
{
  "mcpServers": {
    "dots-bridge": {
      "url": "https://<NAS_LAN_IP>:18766/host/mcp",
      "description": "Send to the owner’s Dot and read the inbox with consumer_id novia-mcp and channel default."
    }
  }
}
```

在 Orca 的 Pi 代理启动环境将 `NODE_EXTRA_CA_CERTS` 设为 `nas.crt` 的绝对路径。新建排障会话后用 `/mcp` 核对远端和宿主工具列表（0.7.6 为 11 个）。独立 Pi CLI 可用 `NODE_EXTRA_CA_CERTS=/private/dots-host-mcp/nas.crt pi mcp list` 检查已信任的配置。通用 MCP 客户端使用相同 URL 和信任证书。

Pi 直连验收使用 `novia-mcp` 和 `default` 补读并确认收件。排障时使用独立的消费身份，避免推进其他客户端的游标。同一消费身份保持一致的 channel。查询历史使用独立的分页游标。

## VPS 的 Mihomo 出口

使用 Mihomo 官方 Linux 发行包并核对 SHA-256。将批准使用的上游节点配置放入 VPS 的 `mihomo/config.yaml`，权限为 `0640`，由管理员写入、Mihomo 服务账户读取。当前管理脚本读取 JSON 格式的 YAML 配置，使用以下监听和路由字段。

- `mixed-port` 为 `17892`，供 Webhook 使用 SOCKS5，并为 Bridge、清理脚本和 Connector 的 R2 请求提供 HTTP 代理。
- `allow-lan` 为 `false`，`bind-address` 为 `127.0.0.1`。
- `mode` 为 `rule`，专用入口的最终 `MATCH` 规则指向已配置的上游节点。

Bridge 在 webhook 路径上使用显式的 `webhook_proxy_url`，通过同一个 SOCKS5 出口做加密 DNS 查询，并连接验证过的目标 IP。代理分流需覆盖该入口收到的数字 IP 连接。Cloudflare Tunnel 和 SSH 使用 VPS 的常规路由。

## 启停与验收

**0.7.5 已启用末项校验及共享入口摘要拒绝。** 客户端升级和回退时按下列步骤核对。

1. 客户端先去掉末尾占位，停止发送工具续轮。Chat `messages` 和 WS 数组 `input` 的末项必须为 user，WS 还要求 `type` 缺省或为 `message`。失败时 Chat 在开始 SSE 前返回 400，WS 返回 error，连接可继续使用。历史工具结果后接新的 user、Chat 顶层工具选项及 WS 字符串输入仍可用。
2. 先在目标 Pi 进程核对 pi-dots 已接管指定模型的压缩和分支摘要，用合成内容确认没有摘要 HTTP 请求。若要求历史留在本机，插件未加载、被替换或接管失败时停用该 Dots 路由。无插件时历史会到达代理及 Connector，未知格式还可能送至 Dot。
3. 共享 VPS 的 [启动脚本](scripts/vps-openai-service.py) 固定 `pi_compaction="reject"`。识别出的 Pi 1.8 摘要返回 400 `pi_compaction_disabled`，可辨认的残缺格式返回 400 `ambiguous_pi_summary`。普通文本和 WS 仍限 300 KiB。仅在接受本地上下文截断的独立实例显式设置 `--pi-compaction empty`，已验证格式才允许最多 4 MiB 并正常空回复。超出适用预算返回 413。启用图片不会扩大摘要预算。详见[协议边界](docs/reference.md#pi-compaction)。
4. 发布前在源码目录的隔离环境运行下列测试。用模拟出口核对被拒续轮及命中摘要的上传和投递均为零，合法新轮只投递一次。不要使用真实历史探测。发现误投或误截断立即停用受影响的路由，按原请求 ID 核查，禁止重派。专用实例可先切回 `reject`，已截断的上下文不会自动恢复。回退应用时同步回退启动脚本，保留当前数据库，旧版本仍需隔离受影响客户端。

```bash
.venv/bin/python -m pytest -q tests/test_openai_protocol.py tests/test_openai_connector.py tests/test_openai_pi_compaction.py tests/test_openai_images.py tests/test_cli.py
```

**0.7.5 已启用请求预算和清理预览计数。** 早期保存的预览可能没有推送计数。

- Connector 先鉴权，再检查 `Content-Length` 和实际字节数。普通 Chat、生成及 WS 限 300 KiB，专用空摘要最多 4 MiB，开图 Chat 和编辑入口最多 28 MiB。开图不会放宽纯文本及摘要预算。硬上限内的坏 JSON、参数或正文超 16,000 码点返回 400，超字节预算返回 413。`stream_options.include_usage` 若传入必须为布尔值。
- 允许大包的入口在读入前限流。开图 Chat 和编辑共用两个槽位，取图也使用同一组槽位。关闭 Chat 图片时，专用 4 MiB 摘要入口独立使用两个槽位。每组最多另有两个输入等待 1 秒，满额或等待超时返回 429。即使本次请求很小也按入口执行。等待 Dot 回复不占槽。取图仍受回复等待期限约束。
- HTTP 整包读入期限 60 秒，超时返回 408。408 和入口限流的 429 均不上传、不入队。排查客户端上行、NAS 缓冲、并发及 R2 传输，避免自动重发。已获得请求 ID 的 504 或断线按原 ID 查结果。升级前在 Bridge 源码目录运行 `.venv/bin/python -m pytest -q tests/test_openai_body.py tests/test_openai_pi_compaction.py tests/test_openai_images.py tests/test_maintenance.py tests/test_cli.py`。

在 VPS 上依次启动各服务。

```bash
/root/workspace/mihomo/service start
/root/workspace/dots-bridge/runtime/service start
/root/workspace/dots-bridge/runtime/openai-service start
/root/workspace/cloudflared/service start
```

当前由管理脚本独立运行，未为 Connector 新增开机自启。把命令末尾替换为 `status` 查看 PID、监听地址和日志位置，替换为 `restart` 重启对应组件。停止整套服务时按相反顺序执行 `stop`。

部署或重启后的检查按层进行。

1. 在 VPS 核对各服务的 `status`，执行 `tailscale serve status` 和 `curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8765/health`。检查 Cloudflare Tunnel 连接数和 Mihomo 的 SOCKS5 监听，经 SOCKS5 探测 OpenAI 回调主机的 HTTPS 连接和证书校验。
2. 从 Mac 验证 NAS HTTPS 的 `/health`、免密的 `/v1/models` 与宿主 MCP 工具发现。公网 OAuth 发现端点应返回 `200`。公网 `/host/mcp`、`/api/subscriptions`、`/v1/models` 和含编码斜杠的 `/api%2Fsubscriptions` 都应由 Cloudflare 返回 `403`。[Pi 检查命令](#pi-接入)
3. 在 VPS 使用 `/root/workspace/dots-bridge/runtime/venv/bin/dots-bridge subscriptions --config /root/workspace/dots-bridge/runtime/bridge.toml` 核对目标 channel 的有效订阅。需要建立订阅时，由目标 Dot 订阅 `app.message.created`。[订阅说明](README.md#4-ask-dots-to-subscribe)
4. 用宿主 MCP 提交有幂等键的测试请求，记录 `request_id` 并断开客户端。重连后核对进度、最终回复及历史页，再确认测试消费游标。启用附件时校验 R2 上传与下载文件的 SHA-256。

| 现象 | 排查 |
| --- | --- |
| Pi 无法连接 | 确认证书与 NAS 地址匹配、Nginx 转发 `/host/mcp`，再核对 VPS 的 Tailscale Serve 和 Bridge `/health`。 |
| 宿主 MCP 返回 `401` | 核对 VPS `host_mcp_token_sha256 = ""` 已生效且客户端使用 `/host/mcp`。 |
| 公网 MCP 或 OAuth 发现失败 | 核对 Cloudflare Tunnel 源站和 WAF 放行路径，按 Ray ID 查询 Cloudflare Security Events。 |
| 订阅请求报 `challenge_failed` | 检查 Mihomo、经代理的 DNS 解析和回调主机的 HTTPS 可达性。 |
| 提交报 `no_subscription` 或 `subscription_required` | 用 `list_subscriptions` 核对有效订阅和 channel。多条匹配时选择目标 `subscription_id`。 |
| 投递已 `accepted`，回复仍 `pending` | 按 `request_id` 查 Dot 的执行记录和 `respond_sync` 调用。调用方超时后可继续查询原请求。 |
| Mac 收图慢 | 在 Clash 连接中核对 R2 域名是否命中 `DIRECT`，分开检查授权、传输和缩图耗时。见[三图测速](#mac-下载-r2-附件测速)。 |
| 附件下载失败 | 签名链接过期时重新获取下载授权。已确认 R2 原件丢失时，核对对象备份。 |

## 清理云端记录

旧 Orca 侧栏的管理入口已移除。运维可通过 VPS CLI 或已授权的私有 Host MCP 工具预览并按编号执行。核对 R2 凭据仅能管理约定桶内的 Bridge 对象。

将 [VPS 清理脚本](scripts/vps-cleanup.py) 安装为 `/root/workspace/dots-bridge/runtime/cleanup`，权限为 `0755`。脚本按现有服务账户运行 Bridge CLI，并加载同一份私有 R2 凭据。它可以在 Bridge 运行时使用。

```sh
/root/workspace/dots-bridge/runtime/cleanup --days 30
/root/workspace/dots-bridge/runtime/cleanup --apply <operation_id>
```

**保留和恢复边界。** Bridge 保存投递及收件副本，Dot 保管对话上下文。项目未配置定时清理。沿用 CLI 的 30 天作为人工预览起点，实际保留期由所有者按恢复需求确定，未执行清理的记录可能长期存在。运行数据的清理和备份轮换分别执行。

| 范围 | 访问及加密 | 保留、责任和恢复 |
| --- | --- | --- |
| VPS SQLite、WAL 及其他伴随文件 | 服务账户和获授权运维可读取正文、事件 JSON、回复、推送、metadata、游标和附件信息。Fernet 保护回调地址与密钥，正文没有应用层加密。 | 运维按 30 天预览并核对未处理数据，批准后按编号清理。逻辑删除不保证覆盖 WAL 或空闲页。用一致的库快照与原 `storage_key` 恢复。 |
| 私有 R2 原件 | 存储管理员、获授权服务及有效签名链接持有者可按各自权限访问。Bridge 上传前未加密原件，存储端加密与生命周期须由桶管理员核实。 | 上传授权 600 秒，过期不删除文件。运维随记录清理核对引用和授权，已删原件只能从独立对象备份恢复。不要按对象年龄单独扫桶。 |
| 发布快照、数据库及对象备份 | 仅运维授权人员访问。建议独立加密并限制解密权限。备份可能含完整消息和凭据。 | 每类最多保留 3 份。建议发布时和每隔 30 天清点一次，核对恢复依赖并验证最新恢复集后，再按批准范围淘汰旧副本。 |
| 服务与代理日志 | Connector 记录请求 ID、耗时和错误类别。NAS 站点及 VPS 连接器配置关闭访问日志，错误日志、隧道和代理日志仍需各自核查。 | 由对应主机运维限制读取，建议保留 7 天后轮换。不要记录正文、授权头或签名链接。日志无法还原消息。 |

**执行前核对。** `cleanup --days 30` 保存候选范围，不删除内容。按最后活动和截止时间选择终态请求及关联回执，另包含旧推送、独立回执和可清理对象。检查 `active`、`uploads`、现存引用及各接收端待处理记录。`shared` 不是全桶共享对象总数。

- 新版按日期预览的 `pushes` 是候选推送数。没有匹配的消费游标，或至少一个全局或同频道游标落后时，该推送计入 `unconfirmed_pushes`。已停用的消费者也可能拉高计数。ACK 仅代表消费位置，不能证明人已阅读。旧版或旧预览缺字段时按未知处理。
- **这些推送仍在删除范围内。** 存在待收件、范围不明或恢复集未核实时先不要执行。通过 `list_history` 和实际消费端确认，不用推进游标来消除提示。处理后重新预览，旧编号不会自动刷新。只有确认范围后才使用相应编号 `--apply`。执行时重新核对活动请求、附件引用及上传保护，仍有 `pending_files` 时检查存储权限和网络，再沿用同一编号续做，每次最多处理 20 个对象。
- `cleanup` 保留消费游标、去重键、指纹和必要删除记录。`prune` 只移除符合条件的请求行，可能使原请求键可再次使用。ACK、授权过期和回复超时都不会清空历史。两种维护命令均不清除备份或日志。

迁移前的附件从迁移时起重新保护一轮上传授权期限，原先缺少登记时间的附件按迁移时间参加按日期清理。

## 备份与恢复

### 2026-12-17 发布环境复核与清理

确认线上 Bridge 和 OpenAI Connector 均使用 `runtime/venv/` 的 0.9.0，旧目录无进程占用后，删除 `runtime/run/acceptance-457909a/` 下的 `venv`、`venv.failed`、`venv.retry.failed`。三套环境均为 11 月 11 日的 0.7.0 验收产物，删除前合计占用 310,607,872 字节（约 296.2 MiB）。保留该目录的其他内容。清理前后 8765、8766 的 `/health` 均返回 HTTP 200，服务未重启。

在 VPS 的 `runtime/` 下执行 `find . -name pyvenv.cfg -print` 复核。除在用环境外，Python 环境副本从 6 套减至 3 套，均位于 `releases/`，版本为 0.7.2、0.7.3、0.7.4。0.7.6 只保留 wheel。后续清点同时检查 `run/` 中的临时验收环境。

### 2026-12-16 备份清点与清理

VPS 按类别合计 `runtime/releases/` 和 `runtime/backups/` 中的副本。运行文件、SQLite 伴随文件、安装包和 Git 历史不计入副本数。

| 类别 | 清理前 → 清理后 | 保留依据 |
| --- | --- | --- |
| VPS 数据库快照 | 9 → 3 | 保留 12 月 15 日三次切换前的 schema 7 数据库 |
| VPS Bridge 配置 | 8 → 3 | 每套保留与快照匹配的 `bridge-before.toml` |
| VPS Python 环境 | 4 → 3 | 保留 0.7.2、0.7.3、0.7.4 及配套脚本，删除 0.6.0 |
| NAS Nginx 配置备份 | 2 → 1 | 保留 `before-v1-4aeca65`，可在撤回图片和聊天入口时对照原有宿主路由 |
| 旧 Mac 收件服务迁移副本 | 2 → 0 | 服务已退役，两份逐文件一致，待发、待归档和未读均为零 |

**VPS 保留清单**（相对 `runtime/releases/`）

| 升级目录 | 可回退版本与源码 | 数据库 |
| --- | --- | --- |
| `bridge-0.7.5-a259828-20261215/` | 0.7.4 · `dce0b07` | `bridge-before.sqlite3` |
| `bridge-0.7.4-466e0f0-20261215/` | 0.7.3 · `cd16422` | `bridge-before.sqlite3` |
| `bridge-0.7.3-4aeca65-20261215/` | 0.7.2 · `6bdd998` | `bridge-before-upgrade.sqlite3` |

**已删除的目录和文件**

- VPS `runtime/backups/` 下的 `pre-457909a`、`pre-457909a-retry`、`pre-457909a-final` 和 `pre-r2-production-0eea218`。前三份是附件升级前的 schema 5 快照，最后一份仅有投产前配置。清理后该目录为空。
- VPS `runtime/releases/` 下的 `host-mcp-78573f0`、`management-0.7.1-20261204` 和 `attachments-0.7.2-6bdd998` 及所含旧包。前两套是 schema 6，后一套是更早的 schema 7。已核实旧提交可从 Git 取得。现场没有可直接回退到 schema 6 的快照。
- NAS `/etc/nginx/conf.d/dots-bridge.conf.pre-host-mcp-78573f0` 缺少宿主 MCP 路由，已删除。现用配置和保留的旧配置分别通过 `nginx -t`。保留版本还包含旧的 IP 规则，回退时只取所需差异。
- Mac 本机 `runtime/backup/` 与 Novia 私有运维库 `my_services/dots-bridge/` 下的 `dots-before-host-mcp-78573f0/` 均已移除，各 19 个文件。私有库以删除提交移除跟踪，未重写历史，旧提交仍可能含凭据。后续运行备份存放在仓库外。
- Mac 源码目录清除了 `build/acceptance/2026-12-15/` 的 5 张无引用验收图、已退役的 `local-service/`（约 131 MiB）、项目其余 7 个 `.pytest_cache`、`.ruff_cache` 和 `__pycache__` 目录、`dist/` 的 0.7.2、0.7.3、0.7.5 共 6 个旧包。本机标为 0.7.2 的构建包含开发中的图片代码，回退使用上表核对过的 VPS 环境。保留项目 `.venv` 和 Pi 测试夹具。

**恢复核验**

清理前对 9 份 SQLite 快照执行完整性、外键、存储密钥和订阅解密检查，解析 8 份配置并核对密钥。淘汰快照中的请求、回执和附件 ID 均可在运行库或保留快照中找到。逐一比对三套保留环境与 Git 中的应用源码，在 VPS 内存临时目录用各自旧版和当前 0.7.6 初始化快照副本并复查完整性，随后移除测试副本。测试未调用 Dot 或下载 R2 原件。

**在线核验**

清理前后两个服务 PID 不变，回环健康检查通过，经 NAS HTTPS 访问 `/health`、`/v1/models` 和 `/api/subscriptions` 均返回 200。未改动运行库、在线配置和 R2 数据。

### 从 0.7.6 恢复

VPS 保留 `runtime/releases/dots_bridge-0.7.6-py3-none-any.whl`，包和在用环境的 25 个 Python 文件均与 `c352ef2` 一致。**最新数据库快照取自升级至 0.7.5 之前**，不包含此后新增的回执。0.7.6 未新增数据快照。优先保留最新库和当前配置，安装包只能恢复应用。

若要退回 0.7.5，检出 `a259828`，使用该版本的锁文件重建环境。退回 0.7.5 及更早版本都需先恢复非空 API 密钥，使用宿主 MCP 时还需配置有效的令牌摘要，协调 NAS 转发认证头和客户端凭据。保留原存储密钥，按目标版本核对启动脚本。按升级流程停启并验证接口，勿直接用旧库覆盖新回执。

### 0.7.5 回退至 0.7.4

VPS 备份目录为 `runtime/releases/bridge-0.7.5-a259828-20261215/`。内含 `venv-0.7.4`、原 `service`、`openai-service`、`cleanup`、`bridge-before.toml`、`bridge-before.sqlite3` 和切换前后的提交记录。回退时保留最新数据库、当前私有配置及已提交请求的编号。

1. 暂停发送工具续轮和可能外发历史的 Pi 路由，确认无在途请求。依次停止 `runtime/openai-service`、`runtime/service`。另存最新 SQLite 及伴随文件、配置、脚本和当前环境。
2. 确认 `source/` 无未提交改动，检出升级前的 `dce0b07`（应用代码与 `466e0f0` 相同）。将 0.7.5 环境移到独立位置，将备份的 `venv-0.7.4` 移回 `runtime/venv`，恢复原 `openai-service` 和权限。旧工厂不接受 `pi_compaction` 参数。本次 `service` 和 `cleanup` 未变。
3. 先启动 Bridge 再启动 Connector。核对安装版本 0.7.4、两个进程和健康端点、NAS 模型列表、宿主工具及数据库完整性。旧版会向前查找 user，缺少摘要拦截和清理预览的推送计数。不要将缺失计数视为零，勿自动重派旧请求。

### 0.7.4 回退至 0.7.3

本次备份位于 `runtime/releases/bridge-0.7.4-466e0f0-20261215/`，包含 `venv-0.7.3`、`bridge-before.toml`、`bridge-before.sqlite3` 和原管理脚本。回退仅涉及 VPS 应用包。保留 NAS、Tailscale、现有配置和最新数据库。

1. 确认工作树干净、无在途任务，先停 `runtime/openai-service`，再停 `runtime/service`。另存当前私有配置、数据库和 `runtime/venv`。
2. 将 `source/` 检出到升级前提交 `cd16422`，将备份中的 `venv-0.7.3` 移至空出的 `runtime/venv`。先启动 Bridge，再启动 Connector。核实包版本、监听端口、两个健康端点和私网模型列表。
3. 回退后非空工具声明会再次触发 400。恢复 0.7.4 时用同样的停启顺序切回 `466e0f0` 和对应环境。不要用升级前数据库覆盖新回执。

### 0.7.3 回退

1. 若只需撤回连接器，先移除 NAS 上增加的 `/v1/` 与专用 `map`，核对后 `nginx -t && nginx -s reload`。部署前快照在 `/etc/nginx/dots-bridge/dots-bridge.conf.before-v1-4aeca65`，恢复前检查后续差异。VPS 执行 `tailscale serve --tcp=18767 off` 和 `runtime/openai-service stop`，保留原生 `18766` 转发。
2. 若需回退主服务，先确认无在途请求，在 VPS 项目目录运行 `runtime/service stop`。保存当前数据库、配置和环境。将 `runtime/releases/bridge-0.7.3-4aeca65-20261215/venv-0.7.2` 移回空出的 `runtime/venv`，将干净的源码切换到 `6bdd998`，运行 `runtime/service start` 并复核版本和私网通道。此升级没有 schema 变更，优先保留最新数据库。快照 `bridge-before-upgrade.sqlite3` 仅供故障恢复，切勿直接覆盖升级后收到的消息。

### 常规备份

- VPS 在停止 Bridge 后备份 `runtime` 中的 `bridge.toml`、`db_path` 对应的 SQLite 文件及可能存在的 WAL。保留原 `storage_key`，并在受保护的备份中保存各服务的管理脚本、权限信息、Tunnel 与代理配置、R2 凭据。源码恢复自对应 Git 版本，运行环境按锁文件重建。
- VPS 回滚优先恢复旧代码及配置，并在 NAS 恢复此前的 Nginx 配置。旧 schema 7 恢复点仅适用于当时的版本。
- R2 对象按对象备份恢复。NAS 备份 Nginx 配置和 TLS 材料，客户端保管 NAS 信任证书。

### Mac 现用文件

旧收件服务和回环转发已退役。当前宿主通过 NAS 访问 VPS，信任证书位于 `/Volumes/WorkSSD/projects/my-services/runtime/dots-host-mcp/nas.crt`，`host.token` 为空。恢复现用服务无需旧收件库。
