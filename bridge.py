import asyncio, http, json, os, time
from urllib.parse import urlparse, parse_qs
import websockets

ALLOWED_USER = int(os.environ.get("ALLOWED_USER", "0"))  # 你的主号 QQ，通过环境变量传入
BRIDGE_TOKEN = os.environ.get("BRIDGE_TOKEN", "")  # 入站 WS 鉴权 token，未配置则拒绝所有连接
DATA = "/data"
INBOX = os.path.join(DATA, "inbox.jsonl")
SEEN = os.path.join(DATA, "seen.txt")
HEARTBEAT = os.path.join(DATA, "heartbeat.json")
SEEN_MAX = 2000

# 连接/心跳状态，随 meta_event 和连接变化原子写入 heartbeat.json，供巡查侧读取告警
# connected 按活跃连接数计算，单个客户端断开不会误报其他客户端掉线
state = {
    "last_heartbeat_at": None,
    "connected": False,
    "connections": 0,
    "self_id": None,
    "status_online": None,
    "status_good": None,
}

def write_heartbeat():
    rec = {
        "updated_at": int(time.time()),
        "last_heartbeat_at": state["last_heartbeat_at"],
        "connected": state["connected"],
        "self_id": state["self_id"],
        "status_online": state["status_online"],
        "status_good": state["status_good"],
    }
    tmp = HEARTBEAT + ".tmp"
    with open(tmp, "w") as f:
        f.write(json.dumps(rec, ensure_ascii=False))
    os.replace(tmp, HEARTBEAT)

def load_seen():
    # 有序 dict：按 seen.txt 的行序恢复插入顺序，淘汰时先淘汰最旧的
    seen = {}
    try:
        with open(SEEN) as f:
            for line in f:
                mid = line.strip()
                if mid:
                    seen[mid] = None
    except FileNotFoundError:
        pass
    return seen

def save_seen(seen):
    mids = list(seen.keys())[-SEEN_MAX:]
    tmp = SEEN + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(mids))
    os.replace(tmp, SEEN)

def seg_parse(message):
    if isinstance(message, str):
        return message, [], None
    out = []
    media = []
    reply_to = None
    for seg in message or []:
        t = seg.get("type")
        d = seg.get("data", {})
        if t == "reply":
            # 引用段：记录被引用消息 id，正文里加标记，原文由消费侧按 id 查
            rid = d.get("id", "")
            if rid:
                reply_to = str(rid)
            out.append("[引用消息]")
        elif t == "forward":
            # 合并转发段：加标记并把转发 id 记进 media
            fid = d.get("id", "")
            out.append("[合并转发]")
            media.append({"type": "forward", "id": fid})
        elif t == "text":
            out.append(d.get("text", ""))
        elif t == "image":
            out.append("[图片]")
            media.append({"type": "image", "file": d.get("file", ""), "url": d.get("url", "")})
        elif t == "record":
            out.append("[语音]")
            media.append({"type": "record", "file": d.get("file", ""), "url": d.get("url", "")})
        elif t == "video":
            out.append("[视频]")
            media.append({"type": "video", "file": d.get("file", ""), "url": d.get("url", "")})
        elif t == "file":
            out.append("[文件:%s]" % (d.get("name") or d.get("file", "")))
            media.append({"type": "file", "file": d.get("file", ""), "name": d.get("name", ""), "file_id": d.get("file_id", ""), "file_size": d.get("file_size", ""), "url": d.get("url", "")})
        elif t == "face":
            out.append("[表情]")
        elif t == "at":
            out.append("[@%s]" % d.get("qq", ""))
    return "".join(out).strip(), media, reply_to

def process_request(connection, request):
    # 握手阶段鉴权：Authorization: Bearer <token>，或 ?access_token=<token>
    if not BRIDGE_TOKEN:
        return connection.respond(http.HTTPStatus.SERVICE_UNAVAILABLE, "BRIDGE_TOKEN not configured\n")
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token:
        qs = parse_qs(urlparse(request.path).query)
        token = (qs.get("access_token") or [""])[0]
    if token != BRIDGE_TOKEN:
        return connection.respond(http.HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
    return None

def handle_meta_event(ev):
    if ev.get("self_id") is not None:
        state["self_id"] = ev.get("self_id")
    if ev.get("meta_event_type") == "heartbeat":
        state["last_heartbeat_at"] = ev.get("time", int(time.time()))
        status = ev.get("status") or {}
        if "online" in status:
            state["status_online"] = status.get("online")
        if "good" in status:
            state["status_good"] = status.get("good")
    write_heartbeat()

async def handler(ws):
    seen = load_seen()
    state["connections"] += 1
    state["connected"] = state["connections"] > 0
    write_heartbeat()
    print("client connected", flush=True)
    try:
        async for raw in ws:
            try:
                ev = json.loads(raw)
            except Exception:
                continue
            if ev.get("post_type") == "meta_event":
                if ev.get("meta_event_type") in ("heartbeat", "lifecycle"):
                    handle_meta_event(ev)
                continue
            if ev.get("post_type") != "message":
                continue
            if ev.get("message_type") != "private":
                continue
            if ev.get("user_id") != ALLOWED_USER:
                continue
            mid = str(ev.get("message_id"))
            if mid in seen:
                continue
            text, media, reply_to = seg_parse(ev.get("message"))
            if not text and not media:
                continue
            rec = {"ts": ev.get("time", int(time.time())), "message_id": mid,
                   "user_id": ev.get("user_id"), "text": text, "media": media,
                   "reply_to": reply_to}
            # 先落 inbox 并刷盘成功，再记 seen：反过来会在崩溃时静默丢消息
            with open(INBOX, "a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            seen[mid] = None
            save_seen(seen)
            print("queued", mid, text[:40], flush=True)
    finally:
        state["connections"] -= 1
        state["connected"] = state["connections"] > 0
        write_heartbeat()
        print("client disconnected", flush=True)

async def main():
    if not BRIDGE_TOKEN:
        print("WARNING: BRIDGE_TOKEN is not set; all inbound connections will be REJECTED (fail closed)", flush=True)
    async with websockets.serve(handler, "0.0.0.0", 8765, max_size=8 * 1024 * 1024,
                                process_request=process_request):
        print("bridge listening 8765", flush=True)
        await asyncio.Future()

asyncio.run(main())
