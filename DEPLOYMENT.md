# Dots Bridge 部署与运维

本页记录 Novia 的部署拓扑、Ubuntu VPS 安装和分层验收。示例中的主机、证书路径和回调 URL 使用实际部署值。Mac 的安装、宿主 API 和收件箱恢复见[本地服务文档](local-service/README.md)。

## 网络和目录

```mermaid
flowchart TB
    subgraph Mac["Mac"]
        Host["Novia 宿主"]
        Local["Dots 本地服务<br/>127.0.0.1:18767"]
        Inbox[("本地 SQLite 与附件归档")]
        Host -->|"/v1 · host token"| Local
        Local <--> Inbox
    end

    NAS["NAS Nginx<br/>LAN :18766"]
    Cloudflare["Cloudflare WAF / Tunnel"]
    Dot["OpenAI Dot"]
    Callback["OpenAI Webhook 入口<br/>触发 Dot"]

    subgraph VPS["Ubuntu VPS"]
        Tailscale["Tailscale Serve<br/>tailnet :18766"]
        Mihomo["Mihomo<br/>127.0.0.1:17892"]

        subgraph Bridge["dots-bridge · 127.0.0.1:8765"]
            API["Starlette · /api/*"]
            MCP["FastMCP · /mcp"]
            Core["DotsBridge<br/>订阅与请求生命周期"]
            DB[("Bridge SQLite<br/>队列、回执、游标、OAuth")]
            Worker["Webhook 投递 worker"]

            API --> Core
            MCP --> Core
            Core <--> DB
            Worker <-->|"投递队列"| DB
        end

        Tailscale --> API
        Worker -->|"SOCKS5"| Mihomo
    end

    Local -->|"HTTPS · API key"| NAS
    NAS -->|"tailnet"| Tailscale
    Dot -->|"公网 HTTPS"| Cloudflare
    Cloudflare -->|"/mcp 和 OAuth"| MCP
    Mihomo -->|"app.message.created"| Callback
```

- **私有入口**通过 NAS 和 Tailscale 转发 `/health` 与 `/api/*`。本地服务先落盘再确认 Bridge 回执，宿主单独确认本地事件。端口 `18765` 供旧版应用和应急转发使用。[SSH 应急](local-service/README.md#ssh-应急与回滚)
- **公网入口**通过 Cloudflare 放行 `/health`、MCP 和 OAuth 路径。Bridge 向 OpenAI 回调地址投递签名 Webhook，Dot 再调用 MCP 工具写入进度、回复、推送或取消。
- **附件**通过 Bridge 申请短期 URL，Mac 和 Dot 直接与 R2 传输字节。[附件链路](#启用-r2-附件)

可选的 OpenAI 兼容连接器是独立进程，默认监听 `127.0.0.1:8766`。它通过 Bridge 私有 HTTP API 将消息转换成 Chat Completions REST/SSE 或 Responses WebSocket。[连接器用法](README.md#openai-connector)

### VPS 目录

| 路径 | 内容 |
| --- | --- |
| `/root/workspace/dots-bridge/source/` | Bridge Git 工作树 |
| `/root/workspace/dots-bridge/runtime/` | `bridge.toml`、SQLite 数据、uv、Python 环境、管理脚本和日志 |
| `/root/workspace/cloudflared/` | Cloudflare 连接器、凭据文件、独立 DNS 配置、管理脚本和日志 |
| `/root/workspace/mihomo/` | Mihomo、私有上游配置、运行数据、管理脚本和日志 |

三个运行目录各自的 `service` 脚本支持 `start`、`stop`、`restart` 和 `status`。进程使用各自的系统用户。恢复到新 VPS 时，随运行目录恢复管理脚本，重建对应的系统用户和目录权限。为服务账户提供到各自目录的路径遍历权限，并按账户设置凭据文件的读取权限。迁移 Bridge 前停服务，并一起备份配置与 SQLite 数据，保留用于读取现有订阅数据的存储密钥。

## Bridge 安装和更新

在新 VPS 上以管理员身份运行。先在当前终端设置 `BRIDGE_REPO_URL`。使用项目所支持的 Python 版本和 uv，生产环境按锁文件安装依赖。

```bash
git clone "$BRIDGE_REPO_URL" /root/workspace/dots-bridge/source
cd /root/workspace/dots-bridge/source
UV_PROJECT_ENVIRONMENT=/root/workspace/dots-bridge/runtime/venv \
  uv sync --locked --no-dev --no-editable --no-python-downloads --python /usr/bin/python3.12
```

新部署使用 `dots-bridge init --config <CONFIG_PATH> --public-url https://<PUBLIC_MCP_HOST>` 初始化。迁移已有部署时使用备份的配置和数据库。更新代码时，先核对 Git 目标与工作树，再停止 Bridge、快进到发布提交、按锁文件同步依赖、检查运行账户可读取虚拟环境并启动。保持 `runtime/bridge.toml` 的私有权限。

```toml
public_base_url = "https://<PUBLIC_MCP_HOST>"
host = "127.0.0.1"
port = 8765
redirect_uri = "<EXACT_CHATGPT_OAUTH_CALLBACK_URL>"
webhook_proxy_url = "socks5://127.0.0.1:17892"
```

首次注册时，先把 `https://<PUBLIC_MCP_HOST>/mcp` 添加为 OAuth 自定义 MCP，使用 `bridge.toml` 配置的客户端 ID。把注册页面复制出的完整回调地址写入 `redirect_uri`，重启 Bridge 后完成授权。默认客户端 ID 为 `dots-bridge`，令牌端点认证方式为 `none`，权限范围为 `events:read messages:reply`。

### 启用 R2 附件

```mermaid
flowchart LR
    Local["Dots 本地服务"]
    Dot["OpenAI Dot"]
    Grant["Bridge 附件服务"]
    R2[("Cloudflare R2<br/>私有桶")]

    Local <-->|"/api/artifacts/*"| Grant
    Dot <-->|"MCP 附件工具"| Grant
    Grant -->|"经 Mihomo 查询对象"| R2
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

图中的虚线表示附件数据流。Dot 和应用使用短期 URL 直接上传和下载。附件由操作者在 R2 手动清理。[附件协议](docs/reference.md#attachments-and-final-sends)

升级前暂停 Dot 监听和主动推送任务，等在途请求完成，停止 Bridge 并备份 SQLite 和配置。升级会迁移到 schema 6。重启后刷新 Dot 的工具列表，用新版技能更新任务指令。回复使用 `send_to_app(kind="reply", request_id=...)`，主动推送使用 `kind="push"`。验证纯文本双向收发后再恢复日常任务。需要回退至 schema 5 时，使用升级前备份，并保留升级后的数据库以供恢复期间产生的记录。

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

Novia 宿主使用 Mac 上的 `http://127.0.0.1:18767/v1/` 和宿主 token。本地服务使用 `nas_https` 模式验证 NAS 证书，携带 Bridge 应用 API 密钥访问 `/api/*`。[宿主 API 与管理命令](local-service/README.md)

### 经 NAS 和 Tailscale

应用主机在局域网内连接 NAS。NAS 和 VPS 加入同一个 Tailscale 网络，应用主机只需能访问 NAS。

1. 在 VPS 使用 Tailscale Serve 将业务端口 `18766` 转发到 Bridge 的回环端口。VPS 防火墙无需开放该公网端口。按 tailnet 的访问策略授权 NAS 访问该业务端口，Bridge 仍会校验应用 API 密钥。

   ```bash
   tailscale serve --bg --tcp=18766 tcp://127.0.0.1:8765
   tailscale serve status
   ```

2. 在 NAS 的 Nginx 增加专用 HTTPS 监听，使用 SAN 包含 `<NAS_LAN_IP>` 的证书，仅允许应用主机访问健康检查和应用 API。将下面的占位符替换为部署值，运行 `nginx -t` 后再重载。

   ```nginx
   server {
       listen <NAS_LAN_IP>:18766 ssl;
       server_name <NAS_LAN_IP>;
       ssl_certificate <NAS_TLS_CERT_PATH>;
       ssl_certificate_key <NAS_TLS_KEY_PATH>;
       ssl_protocols TLSv1.2 TLSv1.3;
       allow <APP_LAN_IP>;
       deny all;

       proxy_http_version 1.1;
       proxy_set_header Host 127.0.0.1:8765;
       proxy_set_header Connection "";
       proxy_connect_timeout 5s;
       proxy_read_timeout 15s;

       location = /health {
           proxy_pass http://<VPS_TAILSCALE_IP>:18766;
       }
       location /api/ {
           proxy_pass http://<VPS_TAILSCALE_IP>:18766;
       }
       location / {
           return 404;
       }
   }
   ```

3. 从可信管理通道取得 NAS 证书或签发 CA 证书，按本地服务文档初始化或更新 `nas.crt`。证书应匹配 `config.json` 中的 NAS 地址，TLS 私钥保留在 NAS。[Mac 配置](local-service/README.md#安装与启动)
4. 从 Mac 验证本地 `/health` 和宿主状态中的 `upstream`、`subscription`。在 NAS HTTPS 入口访问 `/api/subscriptions` 时，不带应用令牌应返回 `401`。NAS 的 `/mcp` 应返回 `404`。VPS 公网地址上的 `18766` 应不可达。

### 旧应用回环转发

旧版 Aion 的 Base URL 为 `http://127.0.0.1:18765`，默认经本机中转连接 NAS。切换中转传输时沿用 Base URL 和 Aion 数据目录，保留原有收件游标和请求关联。

从 Novia 根目录运行 `./scripts/dots_manage relay status` 查看状态，使用 `relay start`、`relay stop` 或 `relay restart` 管理。包装脚本默认选用 `services/runtime/dots-bridge/`。独立检出可在项目根目录运行 `./scripts/manage-tunnel.py`，通过 `DOTS_RELAY_DIR` 指向私有配置目录。

中转脚本使用 Python 3.11+ 和系统的 `ps`、`lsof`。在私有配置目录放置 NAS 的受信证书 `dots-nas.crt`，并在 `tunnel.json` 填写部署值。

```json
{
  "nas_host": "<NAS_LAN_IP>",
  "nas_port": 18766,
  "ssh_target": "<SSH_USER>@<VPS_HOST>",
  "ssh_port": 22
}
```

该目录同时保存 `dots-tunnel.json` 进程记录与 `dots-tunnel.log`。Aion 的应用令牌和客户端配置仍由 Aion 数据目录管理。

### SSH 备用路径

在应用主机设置 `SSH_PORT`、`SSH_USER` 和 `VPS_HOST`，确保本机转发端口可用，再建立 SSH 本地端口转发。

```bash
ssh -NT -p "$SSH_PORT" \
  -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:18765:127.0.0.1:8765 \
  "$SSH_USER@$VPS_HOST"
```

## VPS 独立回调代理

使用 Mihomo 官方 Linux 发行包并核对 SHA-256。将批准使用的上游节点配置放入 VPS 的 `mihomo/config.yaml`，权限为 `0640`，由管理员写入、Mihomo 服务账户读取。当前管理脚本读取 JSON 格式的 YAML 配置，使用以下监听和路由字段。

- `mixed-port` 为 `17892`，供回调使用 SOCKS5，并供 R2 查询使用 HTTP 代理。
- `allow-lan` 为 `false`，`bind-address` 为 `127.0.0.1`。
- `mode` 为 `rule`，专用入口的最终 `MATCH` 规则指向已配置的上游节点。

Bridge 在 webhook 路径上使用显式的 `webhook_proxy_url`，通过同一个 SOCKS5 出口做加密 DNS 查询，并连接验证过的目标 IP。代理分流需覆盖该入口收到的数字 IP 连接。Cloudflare Tunnel 和 SSH 使用 VPS 的常规路由。

## 启停与验收

在 VPS 上依次启动各服务。

```bash
/root/workspace/mihomo/service start
/root/workspace/dots-bridge/runtime/service start
/root/workspace/cloudflared/service start
```

把命令末尾替换为 `status` 查看 PID、监听地址和日志位置，替换为 `restart` 重启对应组件。停止整套服务时按相反顺序执行 `stop`。

部署或重启后的检查按层进行。

1. 在 VPS 核对各服务的 `status`，执行 `tailscale serve status` 和 `curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8765/health`。检查 Cloudflare Tunnel 连接数和 Mihomo 的 SOCKS5 监听，经 SOCKS5 探测 OpenAI 回调主机的 HTTPS 连接和证书校验。
2. 从 Mac 核对本地 `/health`、NAS HTTPS 和宿主业务状态。公网 OAuth 发现端点应返回 `200`。公网 `/api/subscriptions` 和包含编码斜杠的 `/api%2Fsubscriptions` 都应返回 Cloudflare `403`。[Mac 检查命令](local-service/README.md#在-novia-中运行)
3. 在 VPS 使用 `/root/workspace/dots-bridge/runtime/venv/bin/dots-bridge subscriptions --config /root/workspace/dots-bridge/runtime/bridge.toml` 核对目标 channel 的有效订阅。需要建立订阅时，由目标 Dot 订阅 `app.message.created`。[订阅说明](README.md#4-ask-dots-to-subscribe)
4. 端到端联验时提交唯一测试标记，记录 `request_id` 并等待 `reply_status=replied`。在 Dot 授权范围内单独测试 `send_to_app(kind="push")`，在收件箱确认 `kind="push"`。启用附件时核对归档就绪事件和下载文件的 SHA-256。

| 现象 | 排查 |
| --- | --- |
| Mac `/health` 正常，上游报错 | 经 NAS 确认证书与地址匹配、Nginx 监听 `18766`，再核对 VPS 的 Tailscale Serve 和 Bridge `/health`。 |
| 公网 MCP 或 OAuth 发现失败 | 核对 Cloudflare Tunnel 源站和 WAF 放行路径，按 Ray ID 查询 Cloudflare Security Events。 |
| 订阅请求报 `challenge_failed` | 检查 Mihomo、经代理的 DNS 解析和回调主机的 HTTPS 可达性。 |
| 提交报 `no_subscription`，或本地状态为 `missing` / `ambiguous` | 核对 Dot 的订阅是否有效以及 channel 是否一致。多条匹配时选择目标 `subscription_id`。 |
| 投递已 `accepted`，回复仍 `pending` | 按 `request_id` 查 Dot 的执行记录和 `send_to_app(kind="reply")` 调用。调用方超时后可继续查询原请求。 |
| 附件下载失败 | 签名链接过期时重新获取下载授权。已确认 R2 原件丢失时，核对本地归档和备份。 |

## 备份与恢复

- VPS 在停止 Bridge 后备份 `runtime` 中的 `bridge.toml`、`db_path` 对应的 SQLite 文件及可能存在的 WAL。保留原 `storage_key`，并在受保护的备份中保存各服务的管理脚本、权限信息、Tunnel 与代理配置、R2 凭据。源码恢复自对应 Git 版本，运行环境按锁文件重建。
- Mac 停止本地服务后备份整个私有数据目录。恢复时沿用本地数据库里的消费身份和宿主 ACK，同一消费身份只运行一个实例。[Mac 恢复步骤](local-service/README.md#备份与恢复)
- R2 对象独立于两份 SQLite 数据库。需要恢复附件原件时，从 R2 对象备份或 Mac 已归档副本取回。NAS 侧同步保留 Nginx 配置和受保护的 TLS 材料。
