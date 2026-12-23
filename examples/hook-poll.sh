#!/usr/bin/env bash
# Muse 侧 Hook 检测器示例：轮询 dc 上的 inbox.jsonl，有新行就唤醒 Muse 处理。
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
