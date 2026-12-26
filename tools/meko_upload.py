#!/usr/bin/env python3
"""Upload files into a Meko datapack knowledge base (one file per request)."""
import hashlib, json, mimetypes, os, sys, time, urllib.request, urllib.error, uuid

BASE = os.environ.get("MEKO_API_BASE", "https://api.mekodata.ai/api/v1")
KEY = os.environ["MEKO_API_KEY"]
UA = "relay-agent/1.0"
DATAPACK = os.environ["MEKO_DATAPACK_ID"]

def api(path, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
        headers={"Authorization": "Bearer " + KEY, "User-Agent": UA,
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        print("HTTP", e.code, e.read().decode()[:400], file=sys.stderr)
        raise

def multipart_post(url, fields, filepath):
    boundary = "----meko" + uuid.uuid4().hex
    body = bytearray()
    for k, v in fields.items():
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    name = os.path.basename(filepath)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: {ctype}\r\n\r\n".encode()
    with open(filepath, "rb") as f:
        body += f.read()
    body += f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, data=bytes(body), method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.status

def upload(path):
    raw = open(path, "rb").read()
    digest = hashlib.sha256(raw).hexdigest()
    res = api(f"/datapacks/{DATAPACK}/knowledge-bases/upload-url", "POST",
              {"filename": os.path.basename(path), "size": len(raw),
               "content_hash": digest, "client": "relay-build"})["data"]
    if not res.get("already_uploaded"):
        multipart_post(res["url"], res["fields"], path)
    status_url = res["status_url"]
    for i in range(40):
        req = urllib.request.Request(status_url, headers={"Authorization": "Bearer " + KEY, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                st = json.loads(r.read().decode())["data"]
        except urllib.error.HTTPError as e:
            if e.code == 404 and i < 10:
                time.sleep(3)
                continue
            raise
        if st["state"] in ("completed", "failed", "abandoned", "oversized"):
            return st
        time.sleep(3)
    return {"state": "timeout"}

if __name__ == "__main__":
    for p in sys.argv[1:]:
        st = upload(p)
        print(os.path.basename(p), "->", st.get("state"), st.get("message", ""))
