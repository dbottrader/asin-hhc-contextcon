"""Unit tests for meko_bridge.client — fully offline (transport is stubbed).

Run: python3 -m pytest tests/ -q   (or: python3 tests/test_client.py)
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from meko_bridge.client import MekoBridge, MekoError, MekoNotConfigured  # noqa: E402


class StubBridge(MekoBridge):
    """Replaces the HTTP layer: records payloads, replays canned responses."""

    def __init__(self, responses, **kw):
        super().__init__(api_key="mko_tkn_test", **kw)
        self._responses = list(responses)
        self.sent = []
        # The canned responses are scripted for tool calls only; pretend the
        # session handshake already happened so it doesn't consume one.
        self._initialized = True
        self._conversation_id = "conv_stub"

    def _post(self, payload, want_session=False):
        self.sent.append(payload)
        if not self._responses:
            return {}, {}
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, {}


def ok_result(text, req_id=1):
    return {"jsonrpc": "2.0", "id": req_id,
            "result": {"content": [{"type": "text", "text": text}]}}


def test_unplugged_bridge_raises_not_configured():
    b = MekoBridge(api_key="")
    try:
        b.list_datapacks()
    except MekoNotConfigured:
        return
    raise AssertionError("expected MekoNotConfigured")


def test_memory_add_sends_tools_call_with_datapack():
    b = StubBridge([ok_result('{"id": "mem_1"}')])
    out = b.memory_add("dp_1", "Quest 001 closed with two seals.")
    assert out == {"id": "mem_1"}
    call = [p for p in b.sent if p.get("method") == "tools/call"][0]
    assert call["params"]["name"] == "memory_add"
    assert call["params"]["arguments"]["datapack_id"] == "dp_1"
    assert "Quest 001" in call["params"]["arguments"]["text"]


def test_context_search_parses_json_text():
    payload = json.dumps({"memories": [{"id": "m1", "score": 0.91}], "knowledge": []})
    b = StubBridge([ok_result(payload)])
    out = b.context_search("dp_1", "what do we know about Quest 001?")
    assert out["memories"][0]["score"] == 0.91


def test_tool_error_surfaces_as_meko_error():
    err = {"jsonrpc": "2.0", "id": 1,
           "result": {"isError": True, "content": [{"type": "text", "text": "no such datapack"}]}}
    b = StubBridge([err])
    try:
        b.memory_search("nope", "x")
    except MekoError as e:
        assert "no such datapack" in str(e)
        return
    raise AssertionError("expected MekoError")


def test_rpc_error_surfaces():
    b = StubBridge([{"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "method missing"}}])
    try:
        b.call_tool("whatever")
    except MekoError as e:
        assert "method missing" in str(e)
        return
    raise AssertionError("expected MekoError")


def test_sse_body_parsing():
    sse = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n'
    parsed = MekoBridge._parse_body(sse)
    assert parsed["result"] == {}


def test_artifact_roundtrip_arguments():
    b = StubBridge([ok_result('{"ok": true}'), ok_result('{"bytes": "SEALEDBYTES"}')])
    b.artifact_put("dp_1", "HO-123", "SEALEDBYTES")
    out = b.artifact_get("dp_1", "HO-123")
    assert out["bytes"] == "SEALEDBYTES"
    names = [p["params"]["name"] for p in b.sent if p.get("method") == "tools/call"]
    assert names == ["artifact_put", "artifact_get"]


def test_log_trace_serializes_sorted_json():
    b = StubBridge([ok_result('{"ok": true}')])
    b.log_trace("dp_1", "conv_1", {"verdict": "REFUSED", "seq": 7})
    call = [p for p in b.sent if p.get("method") == "tools/call"][0]
    body = call["params"]["arguments"]["output"]
    assert json.loads(body) == {"seq": 7, "verdict": "REFUSED"}
    assert call["params"]["arguments"]["input"] == "system"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(fns)}/{len(fns)} passed")
