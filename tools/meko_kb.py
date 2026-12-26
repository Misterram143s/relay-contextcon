#!/usr/bin/env python3
"""Upload files into a Meko datapack knowledge base over MCP + presigned S3."""
import base64, hashlib, json, os, sys, time, urllib.request, urllib.error, uuid

URL = os.environ.get("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")
KEY = os.environ["MEKO_API_KEY"]
DP = os.environ["MEKO_DATAPACK_ID"]
UA = "relay-agent/1.0"
_id = [0]

def rpc(method, params):
    _id[0] += 1
    body = {"jsonrpc": "2.0", "id": _id[0], "method": method, "params": params}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + KEY, "User-Agent": UA,
                 "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    with urllib.request.urlopen(req, timeout=90) as r:
        raw = r.read().decode()
    for line in raw.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:])
    return json.loads(raw)

def call_tool(name, args):
    out = rpc("tools/call", {"name": name, "arguments": args})
    if "error" in out:
        raise RuntimeError(f"{name}: {out['error']}")
    res = out["result"]
    if res.get("isError"):
        raise RuntimeError(f"{name}: {json.dumps(res)[:400]}")
    parts = res.get("content") or []
    text = "".join(p.get("text", "") for p in parts if p.get("type") == "text")
    try:
        return json.loads(text)
    except Exception:
        return text

def multipart_post(url, fields, filepath, filename, ctype):
    boundary = "----meko" + uuid.uuid4().hex
    body = bytearray()
    for k, v in fields.items():
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n".encode()
    body += open(filepath, "rb").read()
    body += f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, data=bytes(body), method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.status

def upload(path, conversation_id):
    raw = open(path, "rb").read()
    name = os.path.basename(path)
    head = base64.b64encode(raw[:3072]).decode()
    res = call_tool("knowledgebase_upload_document", {
        "filename": name, "size": len(raw),
        "content_hash": hashlib.sha256(raw).hexdigest(),
        "content_head_base64": head, "conversation_id": conversation_id,
        "datapack_id": DP})
    data = res.get("data", res)
    if not data.get("already_uploaded"):
        multipart_post(data["url"], data["fields"], path, name,
                       "text/markdown" if name.endswith(".md") else "application/octet-stream")
    key = data["key"]
    for i in range(3):
        st = call_tool("knowledgebase_document_status", {"document_key": key, "datapack_id": DP, "conversation_id": conversation_id})
        sd = st.get("data", st)
        if sd.get("state") in ("completed", "failed", "abandoned", "oversized"):
            return sd.get("state"), sd.get("message", "")
        time.sleep(2)
    return "pending", ""

if __name__ == "__main__":
    conv = call_tool("conversation_create", {"datapack_id": DP, "title": "relay-adlc knowledge import"})
    cid = (conv.get("data") or conv).get("conversation_id") or (conv.get("data") or conv).get("id")
    print("conversation", cid)
    for p in sys.argv[1:]:
        state, msg = upload(p, cid)
        print(f"{os.path.basename(p)} -> {state} {msg[:80]}", flush=True)
