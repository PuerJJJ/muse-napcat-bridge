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
| `Dockerfile` | bridge 的容器镜像（python:3.12-slim + websockets） |
| `examples/napcat-onebot-config.json` | NapCat OneBot 网络配置示例（HTTP API + 反向 WS） |
| `examples/docker-compose.napcat.yml` | NapCat 容器编排示例（含密码回退登录） |
| `examples/hook-poll.sh` | Muse 侧队列轮询脚本示例（Hook 检测器） |

## 快速开始

1. 准备一台常开的 Linux 服务器（下称 dc），和一个 QQ 小号（**不要用主号当机器人号**）。
2. 按 `examples/docker-compose.napcat.yml` 启动 NapCat，扫码登录小号；在 NapCat 配置里：
   - 开启 HTTP API（建议只监听内网/VPN 网段并设置 token）
   - 添加 WebSocket 客户端指向 bridge：`ws://muse-bridge:8765`
   - 在 `napcat.json` 中开启 `bypass` 全部六项（降低环境检测触发概率）
3. 构建并运行 bridge：
   ```bash
   docker build -t muse-napcat-bridge .
   docker run -d --name muse-bridge --restart unless-stopped \
     --network <与 NapCat 相同的 docker 网络> \
     -v ./data:/data muse-napcat-bridge
   ```
   把 `bridge.py` 里的 `ALLOWED_USER` 改成你自己的主号 QQ。
4. Muse 侧：用 Hook 轮询 `inbox.jsonl`（见 `examples/hook-poll.sh`），有新消息时唤醒一个处理者，由它**在一个闭环内**完成：读上下文 → 以普洱身份写回复 → 经 NapCat HTTP API `send_private_msg` 直发回 QQ。

### 踩过的坑（实现细节，重要）

- **不要做「A 聊天回复 → B 聊天转发」的两段式**：实测中中间层会出现「只写了回复、没执行发送」或转发工具不可用的情况，消息会静默丢失。闭环必须由同一个处理者在一次唤醒内完成发送，并检查 `retcode == 0`。
- **每条回复都要有发送回执**：NapCat 返回的 `message_id` 记进日志，用户问「怎么没回」时能逐条对账。
- 入站侧则相反，要稳：WebSocket 推送 + 落盘队列 + 去重，任何一段挂了重启后都能续上。

## 稳定性说明（重要）

- **腾讯风控不可控**：NapCat 属于非官方协议，机器人号可能被踢下线或要求重新验证（错误码 168 等）。缓解：小号、Linux/Docker 版、锁版本、低频使用、固定 IP/设备。登录态失效时优先用密码回退登录（`ACCOUNT` + `NAPCAT_QUICK_PASSWORD` 环境变量），扫码兜底。
- **版本锁定**：NapCat 与 QQ 版本不要自动升级，新版可能改变协议或触发更严检测。
- **防积压**：消费端必须去重并丢弃过期消息。历史上曾有网关积压 165 条消息反复轰炸用户的教训。
- 本通道适合日常随手聊天，不应作为关键通知的唯一通道；关键通知请双通道发送。

## 安全

- NapCat 的 HTTP API / WebUI 端口**绝不要暴露到公网**，只绑内网或 Tailscale 等 VPN 网段，并设置 token。
- QQ 密码、API token 不要提交到任何仓库；本仓库示例中的值均为占位符。

## License

MIT
