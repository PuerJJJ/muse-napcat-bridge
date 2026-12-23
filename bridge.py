import asyncio, json, os, time
import websockets

ALLOWED_USER = int(os.environ.get("ALLOWED_USER", "0"))  # 你的主号 QQ，通过环境变量传入
DATA = "/data"
INBOX = os.path.join(DATA, "inbox.jsonl")
SEEN = os.path.join(DATA, "seen.txt")

def load_seen():
    try:
        return set(open(SEEN).read().split())
    except FileNotFoundError:
        return set()

def save_seen(s):
    tmp = SEEN + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(list(s)[-2000:]))
    os.replace(tmp, SEEN)

def seg_parse(message):
    if isinstance(message, str):
        return message, []
    out = []
    media = []
    for seg in message or []:
        t = seg.get("type")
        d = seg.get("data", {})
        if t == "text":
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
    return "".join(out).strip(), media

async def handler(ws):
    seen = load_seen()
    async for raw in ws:
        try:
            ev = json.loads(raw)
        except Exception:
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
        text, media = seg_parse(ev.get("message"))
        if not text and not media:
            continue
        seen.add(mid)
        save_seen(seen)
        rec = {"ts": ev.get("time", int(time.time())), "message_id": mid,
               "user_id": ev.get("user_id"), "text": text, "media": media}
        with open(INBOX, "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print("queued", mid, text[:40], flush=True)

async def main():
    async with websockets.serve(handler, "0.0.0.0", 8765, max_size=8 * 1024 * 1024):
        print("bridge listening 8765", flush=True)
        await asyncio.Future()

asyncio.run(main())
