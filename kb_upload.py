"""KB upload — ContextCon milestone 3b.

Meko's knowledgebase_upload_document returns a one-time S3 presigned POST;
this script completes the flow for each record doc: register -> POST the
exact bytes -> poll knowledgebase_document_status until processed.
The presigned fields are single-use grants for one object; they are used
for exactly that upload and never printed or stored.
"""
import base64, hashlib, os, sys, time, urllib.request, uuid

sys.path.insert(0, os.path.dirname(__file__))
from meko_bridge.client import get_bridge  # noqa: E402

DP = "490b56bf-b3f0-4c3a-b80c-5453ead2457d"
DOCS = [
    os.path.expanduser("~/workspace/asinmcp/BINARY-HANDOFF.md"),
    os.path.expanduser("~/workspace/asinmcp/handoff-demo/LIVE-EXCHANGE-002.md"),
    os.path.expanduser("~/workspace/asinmcp/handoff-demo/LIVE-EXCHANGE-001.md"),
]


def s3_post(url: str, fields: dict, filename: str, raw: bytes) -> int:
    boundary = "----meko" + uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: text/markdown\r\n\r\n".encode())
    parts.append(raw + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    body = b"".join(parts)
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


def main() -> int:
    b = get_bridge()
    cid = b.ensure_conversation(DP)
    for path in DOCS:
        raw = open(path, "rb").read()
        name = os.path.basename(path)
        out = b.tool_json("knowledgebase_upload_document", {
            "filename": name, "size": len(raw),
            "content_hash": hashlib.sha256(raw).hexdigest(),
            "content_head_base64": base64.b64encode(raw[:3072]).decode(),
            "conversation_id": cid, "datapack_id": DP, "agent_id": "ace",
        })
        if out.get("already_uploaded"):
            print(f"{name}: already uploaded")
            continue
        code = s3_post(out["url"], out["fields"], name, raw)
        print(f"{name}: S3 POST -> {code}")
        if code not in (200, 201, 204):
            return 1
        for _ in range(20):
            st = b.tool_json("knowledgebase_document_status", {
                "document_key": out["key"], "conversation_id": cid,
                "datapack_id": DP, "agent_id": "ace"})
            status = str(st.get("status") or st.get("state") or st)
            print(f"  status: {status[:120]}")
            if "process" in status.lower() and "ing" in status.lower():
                time.sleep(6)
                continue
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
