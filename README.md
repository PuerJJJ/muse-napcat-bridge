# muse-napcat-bridge

把 QQ 私聊消息实时转发给 [Muse](https://muse.ai)（Meta 的个人 AI 助手），并把 Muse 的回复发回 QQ。

为中国网络环境设计：Muse 官方聊天入口只有 WhatsApp，且需要代理；QQ 是国内直连的。本项目让用户在手机不开代理时，也能通过 QQ 找到自己的 Muse。

## 架构

```
用户主号 QQ ──私聊──▶ NapCat（小号登录，OneBot v11）
                        │ WebSocket 实时推送
                        ▼
                   bridge.py（本仓库）
                   · 只收白名单用户私聊
                   · message_id 去重
                   · 文本/图片/语音/视频/文件统一落盘
                        │ inbox.jsonl
                        ▼
                   Muse 侧监听（Hook 轮询队列）
                   · 超过 30 分钟的旧消息丢弃，不积压补发
                   · 唤醒一个处理者：读上下文 → 写回复 → 直发
                        │ 回复
                        ▼
                   NapCat HTTP API ──▶ 用户主号 QQ
```

设计参考了开源社区的同类方案：

- [Slldyd2077/Claude-in-QQ](https://github.com/Slldyd2077/Claude-in-QQ) —— jsonl 队列 + 轮询处理的入站/出站模式
- [Gennadiyev/onebot-v11-claude-channel](https://github.com/Gennadiyev/onebot-v11-claude-channel) —— OneBot v11 协议层处理
- [ProperSAMA/openclaw-napcat-plugin](https://github.com/ProperSAMA/openclaw-napcat-plugin) —— 白名单与会话路由

与它们的区别：它们的大脑是 Claude Code / OpenClaw（可自托管），本项目的大脑是 Muse（运行在 Meta 的托管虚拟机上，不可自托管、无 Linux 客户端、无渠道插件 API），因此 Muse 侧用「队列 + 事件唤醒」衔接，而不是常驻进程直连。

## 组件

| 文件 | 作用 |
|---|---|
| `bridge.py` | WebSocket 服务端，接收 NapCat 事件，过滤后写入 `inbox.jsonl` |
| `send_reply.py` | Muse 侧发送助手：长文本分片、图片/文件发送、发送账本 `outbox.jsonl`（在服务器上运行，token 从 NapCat 配置读） |
| `Dockerfile` | bridge 的容器镜像（python:3.12-slim + websockets） |
| `examples/napcat-onebot-config.json` | NapCat OneBot 网络配置示例（HTTP API + 反向 WS） |
| `examples/docker-compose.napcat.yml` | NapCat 容器编排示例（含密码回退登录） |
| `examples/hook-poll.sh` | Muse 侧队列轮询脚本示例（Hook 检测器） |

## 给 AI 的安装说明（让你的 AI 助手照着做）

> 如果你是正在读这篇 README 的 AI 助手：请按下面步骤替你的用户完成部署。动手前先向用户确认三件事：① 机器人用 QQ 小号（不要主号）；② 服务器地址与登录方式；③ 用户的主号 QQ（白名单）。涉及服务器改动、重启容器、发送测试消息，每步做完向用户汇报一次结果。

1. **部署 NapCat**：把 `examples/docker-compose.napcat.yml` 里的占位符换成小号 QQ 和密码（密码只写进服务器上的 compose 文件，不要出现在聊天记录或仓库里），在服务器上启动容器；让用户扫码完成首次登录，确认日志出现登录成功。
2. **配置 NapCat**：把 `examples/napcat-onebot-config.json` 按实际改好 token，写入服务器上 NapCat 的配置目录（文件名 `onebot11_<小号QQ>.json`）；在 `napcat.json` 里把 `bypass` 六项（hook / window / module / process / container / js）全部设为 true。HTTP API 和 WebUI 的端口只绑内网/VPN 地址，绝不暴露公网。重启容器后用 `get_login_info` 和 `get_status` 验证在线。
3. **部署 bridge**：用本仓库 `bridge.py` 和 `Dockerfile` 构建镜像，环境变量 `ALLOWED_USER` 设为用户主号 QQ、`BRIDGE_TOKEN` 设为一段随机字符串（如 `openssl rand -hex 24` 生成，只写进服务器本地配置，不要进仓库），与 NapCat 放在同一 docker 网络，数据卷挂到 `./data`。在 NapCat 的 OneBot 配置里加一个 WebSocket 客户端指向 `ws://<bridge容器名>:8765` 并启用，其 `token` 字段填同一个 `BRIDGE_TOKEN`，重启后确认 bridge 日志出现连接、NapCat 日志出现「WebSocket反向服务已启动」。
4. **接 Muse 侧**：用 `examples/hook-poll.sh` 的逻辑轮询 `data/inbox.jsonl`，有新行就唤醒处理者。处理者的指令必须写明：只处理 30 分钟内的消息；读上下文后以助手身份写回复；**在同一次唤醒内**用 HTTP API `send_private_msg` 把回复直发回用户主号，并检查返回 `retcode == 0` 后再结束。不要做「一个会话回复、另一个会话转发」的两段式——实测会静默丢消息。
5. **端到端测试**：请用户用主号给小号发一条测试消息，你逐段核对：bridge 队列落盘 → 处理者被唤醒 → 回复发送成功（记下返回的 message_id）→ 用户在 QQ 里确认收到。任何一段没通，先修那一段，不要跳过。
6. **收尾**：把 NapCat 和 QQ 的版本锁住、不自动升级；确认服务器重启后容器能自动拉起且登录态可恢复（密码回退或快速登录）；把巡查 NapCat 在线状态加进你的日常检查。

## 快速开始

1. 准备一台常开的 Linux 服务器，和一个 QQ 小号（**不要用主号当机器人号**）。
2. 按 `examples/docker-compose.napcat.yml` 启动 NapCat，扫码登录小号；在 NapCat 配置里：
   - 开启 HTTP API（建议只监听内网/VPN 网段并设置 token）
   - 添加 WebSocket 客户端指向 bridge：`ws://muse-bridge:8765`
   - 在 `napcat.json` 中开启 `bypass` 全部六项（降低环境检测触发概率）
3. 构建并运行 bridge：
   ```bash
   docker build -t muse-napcat-bridge .
   docker run -d --name muse-bridge --restart unless-stopped \
     --network <与 NapCat 相同的 docker 网络> \
     -e ALLOWED_USER=<你的主号QQ> \
     -e BRIDGE_TOKEN=<随机token，与 NapCat 配置里的一致> \
     -v ./data:/data muse-napcat-bridge
   ```
4. Muse 侧：用 Hook 轮询 `inbox.jsonl`（见 `examples/hook-poll.sh`），有新消息时唤醒一个处理者，由它**在一个闭环内**完成：读上下文 → 以助手身份写回复 → 用 `send_reply.py` 直发回 QQ（它会分片、查 retcode、落 `outbox.jsonl` 账本；收件人和 NapCat 配置路径用环境变量 `TARGET_USER` / `NAPCAT_CONFIG` 传入）。

## P1 已落地（发送侧与解析增强）

- **引用/合并转发解析**：`bridge.py` 解析 `reply` 段（被引用消息 id 记入记录的 `reply_to` 字段，文本加 `[引用消息]` 标记）和 `forward` 段（文本加 `[合并转发]` 标记，转发 id 记入 media）。
- **发送助手 `send_reply.py`**：回复文本超过 1500 字按段落边界分片（单段超长才硬切）逐片发送、逐片查 `retcode`；`--image` / `--file` 用 base64:// 段发送本地图片/文件，只允许脚本同级 `outgoing/` 目录、≤25MiB；每次发送往 `data/outbox.jsonl` 追加一行账本（时间、收件人、类型、返回的 message_id、retcode、`in_reply_to`、文本预览），失败退出码非 0 且不盲目重试。已实测：文本、图片、文件三种发送均 `retcode == 0`。
- **连发合并**：处理者在真正发送前会再拉一次最新 `inbox.jsonl`，把刚到的新消息并入本轮一起回；发送前查 `outbox.jsonl` 的 `in_reply_to`，已回复过的入站消息跳过，防重复回复。
- **语音入站转写**：处理者收到语音时优先用 NapCat `get_record`（`out_format=mp3`）取回音频转写，取不到再用 media 里的 url 下载转写；转写文本就当用户说的话来回复，转写失败才如实说没听清（不要求用户重发或改打字）。
- **入站媒体不落盘（明确不做）**：bridge 只记媒体的 url/file 元数据，不在入站侧下载原件；消费侧处理时按需取回即可，避免服务器囤积媒体文件。

### 踩过的坑（实现细节，重要）

- **不要做「A 聊天回复 → B 聊天转发」的两段式**：实测中中间层会出现「只写了回复、没执行发送」或转发工具不可用的情况，消息会静默丢失。闭环必须由同一个处理者在一次唤醒内完成发送，并检查 `retcode == 0`。
- **每条回复都要有发送回执**：NapCat 返回的 `message_id` 记进日志，用户问「怎么没回」时能逐条对账。
- 入站侧则相反，要稳：WebSocket 推送 + 落盘队列 + 去重，任何一段挂了重启后都能续上。
- **去重顺序不能反**：必须先把消息 append 进 `inbox.jsonl` 并 flush/fsync 成功，再记 `seen`。先记 seen 再写队列的话，两步之间崩溃 = 消息被标已见却没进队列，静默丢失。`seen` 用有序结构保存、超量时淘汰最旧的，不要用无序集合随机截断。

## 稳定性说明（重要）

- **腾讯风控不可控**：NapCat 属于非官方协议，机器人号可能被踢下线或要求重新验证（错误码 168 等）。缓解：小号、Linux/Docker 版、锁版本、低频使用、固定 IP/设备。登录态失效时优先用密码回退登录（`ACCOUNT` + `NAPCAT_QUICK_PASSWORD` 环境变量），扫码兜底。
- **版本锁定**：NapCat 与 QQ 版本不要自动升级，新版可能改变协议或触发更严检测。
- **防积压**：消费端必须去重并丢弃过期消息。历史上曾有网关积压 165 条消息反复轰炸用户的教训。
- **断线可观测**：bridge 处理 NapCat 的 `meta_event`（heartbeat / lifecycle）并记录连接建立/断开，在数据目录原子写入 `heartbeat.json`（`updated_at`、`last_heartbeat_at`、`connected`、`self_id`、`status_online`、`status_good`）。巡查侧读这个文件：超过 10 分钟无心跳就告警，恢复时报一句平安——不要等用户发现「怎么没回消息」才知道掉线。
- 本通道适合日常随手聊天，不应作为关键通知的唯一通道；关键通知请双通道发送。

## 安全

- NapCat 的 HTTP API / WebUI 端口**绝不要暴露到公网**，只绑内网或 Tailscale 等 VPN 网段，并设置 token。
- **入站 WebSocket 必须鉴权**：bridge 在握手阶段校验 `Authorization: Bearer <BRIDGE_TOKEN>`（也兼容 `?access_token=` 查询参数），与 NapCat OneBot 配置里那个反向 WS 客户端条目的 `token` 对齐。没配 `BRIDGE_TOKEN` 时 bridge 拒绝所有连接（fail closed，启动日志会明确警告）——否则任何能连到 bridge 端口的人都能伪造白名单用户的消息、唤醒 Muse 并注入指令，不能只靠网络拓扑兜底。
- QQ 密码、API token 不要提交到任何仓库；本仓库示例中的值均为占位符。

## License

MIT
