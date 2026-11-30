# Dots 本地服务

一台 Mac 为一个所有者维护一个 Dot 收件箱。宿主通过本地 HTTP 发送消息、读取事件和下载附件。服务在宿主离线期间继续接收回复、归档主动推送和附件。远端上下文由 Dot 维护。[部署架构](../DEPLOYMENT.md#网络和目录)

## 安装与启动

### 独立运行

从本目录运行。Python 版本见 `.python-version`，客户端由同一仓库的父包提供。

```sh
uv sync --locked
.venv/bin/dots-local init --relay ../../local/dots-bridge --bridge-token-file /path/to/private/bridge.token
./manage.py start
.venv/bin/dots-local status
```

`init` 用于新的空目录。默认数据目录是仓库同级的 `local/dots-local-service/`，可通过 `DOTS_LOCAL_DIR` 或命令前置参数 `--data` 指定。初始化导入现有 NAS 地址与受信证书，并复制 Bridge 应用 token。`config.json` 保存 NAS 地址和端口、上游模式、宿主监听端口、channel 和可选的 `subscription_id`。修改配置后重启。证书轮换时从可信管理通道更新 `nas.crt`。

管理脚本支持 `start`、`stop`、`restart`、`status`。默认监听 `127.0.0.1:18767`，标准输出和错误保存在数据目录的 `service.log`。状态检查核验进程身份、端口归属与本地健康。

### 在 Novia 中运行

从 Novia 根目录运行 `./scripts/dots_manage`。它为本地服务、宿主 CLI 和应急中转统一选用 `services/runtime/` 下的私有目录。已有数据时沿用原目录，换机时先恢复备份。[Novia 管理脚本](https://github.com/hoholidayx/novia/blob/main/scripts/dots_manage)

新检出先运行 `(cd services/dots-bridge/local-service && uv sync --locked)` 安装依赖。首次配置空目录时，执行 `./scripts/dots_manage cli init --relay services/runtime/dots-bridge --bridge-token-file /path/to/private/bridge.token`。`--relay` 目录需包含 `tunnel.json` 和 `dots-nas.crt`。

私有目录准备好后，启动并检查本地服务。

```sh
./scripts/dots_manage start
./scripts/dots_manage status
curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:18767/health
./scripts/dots_manage cli status
```

`/health` 验证本地 HTTP 和 SQLite。业务状态另外显示 `upstream`、`subscription`、`initialized`、待发、未读和待归档数量。宿主已接管时，用 `./scripts/dots_manage cli --token-file /path/to/current-host.token status` 查询。订阅缺失时，在目标 Dot 上订阅该 channel 的 `app.message.created`。有多个匹配时，在 `config.json` 设置目标 `subscription_id` 后重启。

## 宿主接入

宿主只需端口和专用凭据。单独运行宿主时使用 `dots-local --port 18767 --token-file /private/host.token COMMAND`。本机管理员可将初始 `host.token` 安全交给宿主。避免向宿主分发整个服务数据目录；同一系统账户下能直接读取该目录的程序属于同一信任域。

```sh
.venv/bin/dots-local upload ./report.txt
.venv/bin/dots-local send '请核对这份附件' --key job-123 --correlation-id thread-9 --attachment LOCAL_ATTACHMENT_ID
.venv/bin/dots-local status LOCAL_MESSAGE_ID
.venv/bin/dots-local inbox --wait 20
.venv/bin/dots-local download LOCAL_ATTACHMENT_ID ./downloaded-report.txt
.venv/bin/dots-local ack LAST_PROCESSED_SEQUENCE
```

接管由本地管理员执行。输出文件须为新文件。命令完成后旧 token 即失效，新宿主从同一个 ACK 位置继续。旧 token 的副本不能确认事件。管理员 CLI 随后也应指定新 token 文件，或用新文件替换数据目录的 `host.token`。

```sh
.venv/bin/dots-local host takeover --output /private/new-host.token
.venv/bin/dots-local --token-file /private/new-host.token inbox
```

### HTTP API

除 `GET /health` 外，端点使用 `Authorization: Bearer <host-token>`。JSON 业务错误包含 `error` 字段。CLI 与宿主使用相同的端点。

| 方法与路径 | 输入与结果 |
| --- | --- |
| POST /v1/attachments?filename=NAME | 请求正文为原始字节，Content-Type 可指定媒体类型。返回 201 和本地 `id`。文件超过 20 MiB 返回 413。 |
| POST /v1/messages | JSON 包含 `text`、`artifact_ids`、必填 `idempotency_key` 和可选 `correlation_id`。支持纯附件，最多四个有序 ID。202 返回持久化的本地 `id`。同键同内容重试返回同一 ID，冲突返回 409。 |
| GET /v1/messages/{id} | 返回本地 ID、远端 request_id、delivery、reply、problem 和原始提交内容。远端 accepted 表示 webhook 接受投递；replied 表示已收到最终答复。 |
| GET /v1/events?wait=SECONDS | wait 为 0 至 30 秒。读取共享已确认位置后的最多 100 条，响应为 `{"events":[...]}`。每条含稳定 id、sequence 和 kind，消息包含 text、message_id、request_id、关联标记及有序附件 ID。push 没有关联请求。 |
| POST /v1/events/ack | `{"sequence":整数}` 确认当前宿主已读批次的连续前缀。先完成自己的持久处理再确认，重复投递按事件 ID 去重。 |
| GET /v1/attachments/{id} | 成功时返回下载文件与 X-Content-SHA256；归档中返回 409，归档时发现源对象已丢失或改变返回 410。 |
| GET /v1/status | 本地队列与连接诊断。 |
| GET /health | 本地 HTTP 和数据库可读取时返回 200。 |

首次初始化分页找到接管时的收件末尾，基线就绪前发件返回 503。此后断线时仍可在本地排队。发送状态有临时网络错误时继续重试；已尝试投递超过一小时且缺少可确认远端 ID 的消息进入 `needs_review`，先核对远端记录再决定是否另发。接收到的替代取消呈现为 `cancel` 事件。宿主读取超时只结束本次读取。

订阅过期或撤销导致远端请求取消时，本地收件箱会收到关联请求的 `cancel` 事件。再次发送已归档附件时，若 Bridge 明确报告 R2 原件缺失，本地服务使用归档文件重新上传，此时消息状态为 `local_reupload`。同一条消息的重试复用替换附件的上传标识。

服务将附件任务和原始收件一起提交到 SQLite，再确认上游。附件下载独立进行，完成时出现 `attachment_ready`；临时错误会重试，已确认丢失的源对象产生 `attachment_unavailable`。本地会保留 ACK 过的记录和归档原件。按磁盘余量安排备份；当前版本不会自动删除历史或已上传的临时业务文件。

`attachment_ready` 的 `artifact_id` 和消息 `attachments[].id` 均为本地附件 ID。就绪事件和已就绪的附件条目会提供 `content_type`、`size` 和 `sha256`。类型取自发送方，长度和摘要在写入归档时计算。宿主可据此选择预览，缺少这些字段的旧回执仍可按 ID 下载。远端 Dot 需要查看原件时，使用远端附件 ID 调用 `get_artifact_download`。[Dot 取件工具](../src/dots_bridge/mcp.py)

## SSH 应急与回滚

日常使用 `nas_https` 直连 NAS。以下命令从 Novia 根目录执行。独立检出从本目录使用 `../scripts/manage-tunnel.py` 和 `./manage.py`，分别通过 `DOTS_RELAY_DIR`、`DOTS_LOCAL_DIR` 选择现有私有目录。

1. 运行 `./scripts/dots_manage relay start --transport ssh`，通过 `./scripts/dots_manage relay status` 确认显示 `via ssh`。已有 NAS 中转在运行时，用 `./scripts/dots_manage relay restart --transport ssh` 切换。
2. 将私有 `config.json` 的 `mode` 改为 `ssh_loopback`，运行 `./scripts/dots_manage restart` 和 `./scripts/dots_manage cli status`。传输切换沿用同一数据库和消费身份。
3. NAS 恢复后将 `mode` 改回 `nas_https`，重启本地服务并确认订阅正常。仅供应急使用的中转可用 `./scripts/dots_manage relay stop` 关闭。旧应用仍依赖 `18765` 时，运行 `./scripts/dots_manage relay restart --transport nas` 切回 NAS。

需要回退至旧应用直连流程时，停止本地服务，保留数据目录，并按部署文档恢复 `18765` 中转。已落盘但尚未发出的本地请求会在下次启动本服务时续发。[旧应用回环转发](../DEPLOYMENT.md#旧应用回环转发)

## 备份与恢复

停止本服务并确认进程退出后，将**整个私有数据目录**复制到受保护的位置，包括配置、证书、凭据、`inbox.sqlite3` 及可能存在的 WAL 和 `files/` 附件目录。当前宿主 token 若保存在目录之外，单独备份。恢复到新目录后，以 `DOTS_LOCAL_DIR` 指向副本启动。原实例保持停止，同一 Bridge 消费身份只运行一个实例。恢复保留副本时刻的宿主凭据和未读位置，必要时重新接管。服务补读从副本游标到远端已确认位置的事件。备份之后才在本地创建且未进入备份的发件或宿主确认无法从副本还原。

## 开发验证

```sh
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked ruff format --check .
uv build
```

自动测试使用临时 SQLite、受控 HTTP/TLS 和对象传输 fixture。真实联验另外使用部署的 default 订阅和私有 R2，凭据保存在源码目录之外。
