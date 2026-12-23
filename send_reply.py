#!/usr/bin/env python3
"""QQ 中转发送助手：把 Muse 的回复经 NapCat HTTP API 发回指定 QQ。

- token 从 NapCat 的 OneBot 配置文件里读，不写死、不打印。
- 文本超过 1500 字按段落边界分片，逐片发送并逐片检查 retcode。
- --image / --file 发送 dc03 本地文件（base64:// 段），只允许脚本同级 outgoing/ 目录、≤25MiB。
- 每次发送都往 data/outbox.jsonl 追加一行账本，供对账和防重复回复。
- 失败退出码非 0、错误写 stderr，不盲目重试。
"""
import argparse, base64, json, os, sys, time, urllib.request, urllib.error
from pathlib import Path

BASE = Path(__file__).resolve().parent
# 公开库版：路径和收件人都不写真实值，用环境变量传入
#   NAPCAT_CONFIG  NapCat 的 onebot11_<机器人QQ>.json 路径
#   TARGET_USER    收件人（你的主号 QQ）
NAPCAT_CONFIG = os.environ.get("NAPCAT_CONFIG", "")
TARGET_USER = int(os.environ.get("TARGET_USER", "0"))
OUTGOING = BASE / "outgoing"
OUTBOX = BASE / "data" / "outbox.jsonl"
MAX_FILE = 25 * 1024 * 1024
CHUNK = 1500


def load_api():
    if not NAPCAT_CONFIG:
        print("set NAPCAT_CONFIG to your onebot11_<bot>.json path", file=sys.stderr)
        sys.exit(2)
    if not TARGET_USER:
        print("set TARGET_USER to the recipient QQ", file=sys.stderr)
        sys.exit(2)
    cfg = json.load(open(NAPCAT_CONFIG))
    srv = cfg["network"]["httpServers"][0]
    token = srv.get("token", "")
    port = srv["port"]
    override = os.environ.get("NAPCAT_API_BASE")
    if override:
        return override.rstrip("/"), token
    host = srv.get("host") or ""
    candidates = []
    if host and host not in ("0.0.0.0", "::"):
        candidates.append(host)
    else:
        # 配置里是通配地址时逐个探活：本机 NapCat 端口可能只发布在
        # Tailscale IP 上，127.0.0.1 同端口可能是别的服务，必须验明正身
        candidates.append("127.0.0.1")
        try:
            import subprocess
            ts = subprocess.run(["tailscale", "ip", "-4"], capture_output=True,
                                text=True, timeout=5).stdout.strip().splitlines()
            if ts:
                candidates.append(ts[0].strip())
        except Exception:
            pass
    for cand in candidates:
        base = "http://%s:%s" % (cand, port)
        try:
            req = urllib.request.Request(base + "/get_status",
                                         headers={"Authorization": "Bearer " + token})
            with urllib.request.urlopen(req, timeout=5) as r:
                resp = json.loads(r.read().decode())
            if isinstance(resp, dict) and ("retcode" in resp or "status" in resp):
                return base, token
        except Exception:
            continue
    print("cannot reach NapCat HTTP API on any candidate host", file=sys.stderr)
    sys.exit(1)


def chunk_text(text, limit=CHUNK):
    if len(text) <= limit:
        return [text]
    # 按行聚合段落（空行视为段落边界，保留在上一段末尾）
    paras = []
    cur = ""
    for line in text.split("\n"):
        cur = line if not cur else cur + "\n" + line
        if line.strip() == "":
            paras.append(cur)
            cur = ""
    if cur:
        paras.append(cur)
    chunks, cur = [], ""
    for para in paras:
        if len(para) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
            for i in range(0, len(para), limit):
                chunks.append(para[i:i + limit])
        elif len(cur) + (1 if cur else 0) + len(para) <= limit:
            cur = para if not cur else cur + "\n" + para
        else:
            chunks.append(cur)
            cur = para
    if cur:
        chunks.append(cur)
    return [c for c in chunks if c != ""]


def log_outbox(kind, retcode, message_id, in_reply_to, preview):
    rec = {"ts": int(time.time()), "to": TARGET_USER, "kind": kind,
           "message_id": message_id, "retcode": retcode,
           "in_reply_to": in_reply_to or None, "text_preview": preview[:80]}
    OUTBOX.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTBOX, "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def send(api, token, message, kind, in_reply_to, preview):
    body = json.dumps({"user_id": TARGET_USER, "message": message}).encode()
    req = urllib.request.Request(api + "/send_private_msg", data=body,
                                 headers={"Authorization": "Bearer " + token,
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            resp = json.loads(r.read().decode())
    except Exception as e:
        log_outbox(kind, None, None, in_reply_to, preview)
        print("send failed (%s): %s" % (kind, e), file=sys.stderr)
        sys.exit(1)
    retcode = resp.get("retcode")
    mid = (resp.get("data") or {}).get("message_id")
    log_outbox(kind, retcode, mid, in_reply_to, preview)
    if retcode != 0:
        print("send failed (%s): retcode=%s %s" % (kind, retcode, resp.get("message") or resp.get("wording") or ""), file=sys.stderr)
        sys.exit(1)
    return mid


def check_outgoing(path):
    p = Path(path).resolve()
    root = OUTGOING.resolve()
    if root not in p.parents and p != root:
        print("refused: file must be under %s" % root, file=sys.stderr)
        sys.exit(2)
    if not p.is_file():
        print("refused: file not found: %s" % p, file=sys.stderr)
        sys.exit(2)
    if p.stat().st_size > MAX_FILE:
        print("refused: file over 25MiB: %s" % p, file=sys.stderr)
        sys.exit(2)
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", help="回复文本（不给则读 stdin）")
    ap.add_argument("--text-file", help="从文件读回复文本")
    ap.add_argument("--image", help="发送图片（outgoing/ 下的本地路径）")
    ap.add_argument("--file", help="发送文件（outgoing/ 下的本地路径）")
    ap.add_argument("--in-reply-to", default="", help="本轮覆盖的入站 message_id，逗号分隔")
    args = ap.parse_args()

    text = args.text
    if text is None and args.text_file:
        text = open(args.text_file).read()
    if text is None and not args.image and not args.file:
        if not sys.stdin.isatty():
            text = sys.stdin.read()
    in_reply_to = args.in_reply_to or None

    api, token = load_api()
    sent = []
    if text and text.strip():
        for chunk in chunk_text(text.strip()):
            mid = send(api, token, [{"type": "text", "data": {"text": chunk}}],
                       "text", in_reply_to, chunk)
            sent.append(mid)
    if args.image:
        p = check_outgoing(args.image)
        b64 = base64.b64encode(p.read_bytes()).decode()
        mid = send(api, token, [{"type": "image", "data": {"file": "base64://" + b64}}],
                   "image", in_reply_to, "[image] " + p.name)
        sent.append(mid)
    if args.file:
        p = check_outgoing(args.file)
        b64 = base64.b64encode(p.read_bytes()).decode()
        mid = send(api, token, [{"type": "file", "data": {"file": "base64://" + b64, "name": p.name}}],
                   "file", in_reply_to, "[file] " + p.name)
        sent.append(mid)
    if not sent:
        print("nothing to send", file=sys.stderr)
        sys.exit(2)
    print(json.dumps({"ok": True, "message_ids": sent}))


if __name__ == "__main__":
    main()
