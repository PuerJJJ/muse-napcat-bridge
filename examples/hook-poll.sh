#!/usr/bin/env bash
# Muse 侧 Hook 检测器示例：轮询服务器上的 inbox.jsonl，有新行就唤醒处理者。
# 处理者的指令要点（在 Hook 的 prompt 里写明）：
#   1. 只处理 30 分钟内的消息，更旧的丢弃（防积压补发）；
#   2. 读旁聊天/历史上下文后以助手身份写回复；
#   3. 在同一次唤醒内用仓库根目录的 send_reply.py 直发回 QQ（自动分片、查
#      retcode、落 outbox.jsonl 账本）—— 不要做「回复交给另一个会话转发」
#      的两段式，实测会丢消息。
#   4. 发送前再拉一次最新 inbox：把刚到的连发新消息并入本轮一起回；发送前
#      查 outbox.jsonl 的 in_reply_to，已回复过的入站消息跳过防重复。
# 依赖 $HATCH_HOOK_RUNTIME / $HATCH_HOOK_STATE_DIR（Muse Hook 运行时提供）。
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

STATE="$HATCH_HOOK_STATE_DIR/last_line"
LAST=0
[ -f "$STATE" ] && LAST=$(cat "$STATE")

# 经 SSH 读取远端队列行数与新增内容（按你的服务器连接方式替换）
NEW_LINES=$(ssh [YOUR_SERVER] 'cat ~/qq-relay/data/inbox.jsonl 2>/dev/null | wc -l' || echo 0)

if [ "$NEW_LINES" -gt "$LAST" ]; then
  PAYLOAD=$(ssh [YOUR_SERVER] "sed -n '$((LAST+1)),${NEW_LINES}p' ~/qq-relay/data/inbox.jsonl")
  if [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ]; then
    echo "$NEW_LINES" > "$STATE"
  fi
  wake "qq-relay: $((NEW_LINES-LAST)) new message(s)" "$PAYLOAD"
else
  silent "no new qq messages" '{}'
fi
