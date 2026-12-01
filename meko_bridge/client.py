"""meko_bridge — a small MCP JSON-RPC client for Meko (Yugabyte's context engine).

ContextCon entry, milestone 2. Meko has no Python SDK, so this speaks the
documented MCP surface directly: one shared endpoint, Bearer API key, and a
`datapack_id` (or name) per tool call.

Design rules (from the integration scope, do not bend):
- Meko stores and retrieves context; it is never the source of truth. Seals
  (Ed25519 over the ASNB envelope) and the hash-chained mesh ledger are.
- The API key comes from the environment variable MEKO_API_KEY. It is never
  written to disk, logged, or placed in this repo.
- The bridge must be safe to leave unplugged: with no key configured, every
  operation raises MekoNotConfigured and the rest of the system carries on.

Transport: JSON-RPC 2.0 over HTTPS POST to https://mcp.mekodata.ai/mcp.
If the server requires an MCP session handshake (initialize), the client
performs it lazily on first use and reuses the session id afterwards.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.request
import urllib.error

MCP_URL = "https://mcp.mekodata.ai/mcp"
PROTOCOL_VERSION = "2025-03-26"
CLIENT_INFO = {"name": "asin-hhc-meko-bridge", "version": "0.1.0"}


class MekoError(Exception):
    """Any failure talking to Meko. Carries the server's message when known."""


class MekoNotConfigured(MekoError):
    """No API key configured — the bridge is unplugged, by design."""


class MekoBridge:
    AGENT_ID = "ace"

    def __init__(self, api_key: str | None = None, url: str = MCP_URL, timeout: float = 30.0,
                 agent_id: str = "ace"):
        # Per-instance agent identity: Meko scopes memory collections per
        # agent_id, which is how separate agents share one datapack.
        self.AGENT_ID = agent_id
        self._api_key = api_key if api_key is not None else os.environ.get("MEKO_API_KEY", "")
        # Connector mode: the key lives in Muse's Secure Vault (connector
        # custom.meko) and reaches the request through the surrogate swap;
        # no key value ever touches this process.
        self._via_connector = os.environ.get("MEKO_VIA_CONNECTOR") == "1"
        self._url = url
        self._timeout = timeout
        self._req_id = 0
        self._session_id: str | None = None
        self._initialized = False
        # Live Meko (verified 2026-12-01) scopes every call to a conversation
        # created with conversation_create; the bridge owns one per instance.
        self._conversation_id: str | None = None
        # artifact_put returns a content_hash; artifact_get needs it. The
        # bridge remembers name -> hash for artifacts it put this process.
        self._artifact_hashes: dict[str, str] = {}

    # ------------------------------------------------------------------
    # transport
    # ------------------------------------------------------------------
    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _post(self, payload: dict, want_session: bool = False) -> tuple[dict, dict]:
        if not self._api_key and not self._via_connector:
            raise MekoNotConfigured(
                "MEKO_API_KEY is not set; the Meko bridge is unplugged and the "
                "rest of the system should carry on without it."
            )
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST")
        if self._via_connector:
            sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
            from dynamic_credentials import add_surrogate_to_request
            add_surrogate_to_request(req, "custom.meko", allowed_hosts=["mcp.mekodata.ai"])
        else:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        if self._session_id:
            req.add_header("Mcp-Session-Id", self._session_id)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                headers = {k.lower(): v for k, v in resp.headers.items()}
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500] if e.fp else ""
            raise MekoError(f"Meko HTTP {e.code}: {detail}") from e
        except urllib.error.URLError as e:
            raise MekoError(f"Meko unreachable: {e.reason}") from e
        if want_session:
            sid = headers.get("mcp-session-id")
            if sid:
                self._session_id = sid
        return self._parse_body(raw), headers

    @staticmethod
    def _parse_body(raw: str) -> dict:
        """MCP servers answer either plain JSON or an SSE stream of JSON lines."""
        raw = raw.strip()
        if not raw:
            return {}
        if raw.startswith("{"):
            return json.loads(raw)
        # SSE: collect `data:` lines, take the last JSON object.
        last: dict = {}
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk and chunk != "[DONE]":
                    try:
                        last = json.loads(chunk)
                    except json.JSONDecodeError:
                        pass
        if not last:
            raise MekoError(f"Unparseable Meko response: {raw[:200]!r}")
        return last

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        payload = {"jsonrpc": "2.0", "id": self._next_id(), "method": method}
        if params is not None:
            payload["params"] = params
        data, _ = self._post(payload)
        if "error" in data and data["error"]:
            err = data["error"]
            raise MekoError(f"Meko RPC error {err.get('code')}: {err.get('message')}")
        return data.get("result", {})

    def _notify(self, method: str, params: dict | None = None) -> None:
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        try:
            self._post(payload)
        except MekoError:
            pass  # notifications are best-effort

    def ensure_session(self) -> None:
        """Perform the MCP initialize handshake once, if the server wants one.

        Some MCP HTTP servers accept tools/call directly; if initialize fails
        we remember that and proceed without a session rather than failing the
        whole bridge.
        """
        if self._initialized:
            return
        self._initialized = True
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            },
        }
        try:
            data, _ = self._post(payload, want_session=True)
            if "error" in data and data["error"]:
                return  # server doesn't do sessions; direct calls it is
            self._notify("notifications/initialized")
        except MekoError:
            return

    # ------------------------------------------------------------------
    # tool calls
    # ------------------------------------------------------------------
    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        self.ensure_session()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            text = self._content_text(result)
            raise MekoError(f"Meko tool {name} failed: {text}")
        return result

    @staticmethod
    def _content_text(result: dict) -> str:
        parts = []
        for item in result.get("content", []) or []:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text", ""))
        return "\n".join(parts)

    def tool_json(self, name: str, arguments: dict | None = None) -> dict | list:
        """Call a tool and parse its text content as JSON (Meko's convention)."""
        result = self.call_tool(name, arguments)
        text = self._content_text(result)
        if not text:
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"text": text}

    # ------------------------------------------------------------------
    # datapacks
    # ------------------------------------------------------------------
    def ensure_conversation(self, datapack_id: str | None = None) -> str:
        """The live server scopes every call to a conversation; create the
        bridge's one conversation lazily and reuse it."""
        if self._conversation_id:
            return self._conversation_id
        args: dict = {"agent_id": self.AGENT_ID, "title": "asin-hhc contextcon bridge"}
        if datapack_id:
            args["datapack_id"] = datapack_id
        out = self.tool_json("conversation_create", args)
        cid = out.get("id") or out.get("conversation_id")
        if not cid:
            raise MekoError(f"conversation_create returned no id: {out!r}")
        self._conversation_id = cid
        return cid

    def list_datapacks(self) -> dict | list:
        return self.tool_json("datapack_list",
                              {"conversation_id": self.ensure_conversation()})

    def describe_datapack(self, datapack_id: str) -> dict | list:
        return self.tool_json("datapack_describe",
                              {"datapack_id": datapack_id,
                               "conversation_id": self.ensure_conversation(datapack_id)})

    # ------------------------------------------------------------------
    # memory  (live schema: text + conversation_id, verified 2026-12-01)
    # ------------------------------------------------------------------
    def memory_add(self, datapack_id: str, content: str, **extra) -> dict | list:
        args = {"text": content, "datapack_id": datapack_id,
                "conversation_id": self.ensure_conversation(datapack_id),
                "agent_id": self.AGENT_ID}
        args.update(extra)
        return self.tool_json("memory_add", args)

    def memory_search(self, datapack_id: str, query: str, **extra) -> dict | list:
        args = {"query": query, "datapack_id": datapack_id,
                "conversation_id": self.ensure_conversation(datapack_id),
                "agent_id": self.AGENT_ID}
        args.update(extra)
        return self.tool_json("memory_search", args)

    def memory_promote(self, datapack_id: str, memory_id: str, **extra) -> dict | list:
        args = {"memory_ids": [memory_id], "datapack_id": datapack_id,
                "conversation_id": self.ensure_conversation(datapack_id),
                "agent_id": self.AGENT_ID}
        args.update(extra)
        return self.tool_json("memory_promote", args)

    def context_search(self, datapack_id: str, query: str, **extra) -> dict | list:
        args = {"query": query, "datapack_id": datapack_id,
                "conversation_id": self.ensure_conversation(datapack_id),
                "agent_id": self.AGENT_ID}
        args.update(extra)
        return self.tool_json("context_search", args)

    # ------------------------------------------------------------------
    # artifacts (byte-intact sealed envelopes live here)
    # Live schema: put takes filename/content_base64/content_type and
    # returns a content_hash; get takes that hash. The bridge maps the
    # caller-facing name to the hash so callers keep using names.
    # ------------------------------------------------------------------
    def artifact_put(self, datapack_id: str, name: str, content: str, **extra) -> dict | list:
        try:
            raw = base64.b64decode(content)
        except Exception:
            raw = content.encode("utf-8")
        local_hash = hashlib.sha256(raw).hexdigest()
        args = {"filename": name, "content_base64": content,
                "content_type": "application/octet-stream",
                "datapack_id": datapack_id,
                "conversation_id": self.ensure_conversation(datapack_id),
                "agent_id": self.AGENT_ID}
        args.update(extra)
        out = self.tool_json("artifact_put", args)
        if isinstance(out, dict):
            self._artifact_hashes[name] = out.get("content_hash") or local_hash
            out.setdefault("content_hash", self._artifact_hashes[name])
            out.setdefault("sha256", local_hash)
        else:
            self._artifact_hashes[name] = local_hash
        return out

    def artifact_get(self, datapack_id: str, name: str, **extra) -> dict | list:
        if len(name) == 64 and all(c in "0123456789abcdef" for c in name.lower()):
            content_hash = name.lower()
        elif name in self._artifact_hashes:
            content_hash = self._artifact_hashes[name]
        else:
            raise MekoError(
                f"artifact_get: no content_hash known for '{name}' in this "
                "process — pass the sha256/content_hash from artifact_put.")
        args = {"content_hash": content_hash, "datapack_id": datapack_id,
                "conversation_id": self.ensure_conversation(datapack_id),
                "agent_id": self.AGENT_ID}
        args.update(extra)
        out = self.tool_json("artifact_get", args)
        if isinstance(out, dict) and "content_base64" in out and "content_b64" not in out:
            out["content_b64"] = out["content_base64"]
        return out

    # ------------------------------------------------------------------
    # conversations / decision traces
    # Live schema: a message is an input/output pair (verified 2026-12-01);
    # the bridge maps its role -> input, content -> output.
    # ------------------------------------------------------------------
    def conversation_create(self, datapack_id: str, **extra) -> dict | list:
        cid = self.ensure_conversation(datapack_id)
        return {"conversation_id": cid, "id": cid}

    def conversation_add_message(self, datapack_id: str, conversation_id: str,
                                 role: str, content: str, **extra) -> dict | list:
        args = {
            "datapack_id": datapack_id,
            "conversation_id": conversation_id,
            "input": role,
            "output": content,
            "agent_id": self.AGENT_ID,
        }
        args.update(extra)
        return self.tool_json("conversation_add_message", args)

    def conversation_list(self, datapack_id: str, **extra) -> dict | list:
        args = {"datapack_id": datapack_id, "agent_id": self.AGENT_ID}
        args.update(extra)
        return self.tool_json("conversation_list", args)

    def conversation_get(self, datapack_id: str, conversation_id: str,
                         include_messages: bool = True) -> dict | list:
        return self.tool_json("conversation_get", {
            "datapack_id": datapack_id, "conversation_id": conversation_id,
            "include_messages": include_messages, "agent_id": self.AGENT_ID})

    def log_trace(self, datapack_id: str, conversation_id: str, trace: dict) -> dict | list:
        """Record one decision trace as a conversation message (JSON body)."""
        return self.conversation_add_message(
            datapack_id, conversation_id, "system", json.dumps(trace, sort_keys=True)
        )


def get_bridge() -> MekoBridge:
    """Bridge from the environment; raises MekoNotConfigured when unplugged."""
    bridge = MekoBridge()
    if not bridge._api_key and not bridge._via_connector:
        raise MekoNotConfigured("MEKO_API_KEY is not set")
    return bridge
