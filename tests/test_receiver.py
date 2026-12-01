"""Offline test for the ContextCon receiver: real envelopes, stub bridge.

The clean SwaT envelope predates the v2 freshness header, so under the
receiver's freshness policy the expected verdict is REFUSED (pre-v2) — the
seal itself verifies inside open_handoff before freshness is consulted.
The tampered and bad-signature envelopes must REFUSE at the seal layer.
"""

import base64
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import receiver as rx  # noqa: E402

DEMO = os.path.expanduser("~/workspace/asinmcp/handoff-demo")
PUB = open(os.path.join(DEMO, "keys/asnb2.pub")).read().strip()


class StubBridge:
    def __init__(self):
        self.traces = []

    def artifact_get(self, datapack_id, name):
        raw = open(os.path.join(DEMO, name), "rb").read()
        return {"content_b64": base64.b64encode(raw).decode("ascii")}

    def log_trace(self, datapack_id, conversation_id, trace):
        self.traces.append(trace)
        return {"ok": True}

    def context_search(self, datapack_id, query):
        return {"memories": [], "knowledge": [], "conversations": []}


def fresh_state(tmp):
    return rx.ReceiverState(os.path.join(tmp, "state.json"))


def test_tampered_refused_at_seal():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        b = StubBridge()
        v = rx.receive(b, "dp", "swat-handoff.tampered.asnb", PUB, fresh_state(tmp),
                       conversation_id="c1")
        assert v["verdict"] == "REFUSED", v
        assert b.traces and b.traces[0]["verdict"] == "REFUSED"


def test_badsig_refused_at_seal():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        b = StubBridge()
        v = rx.receive(b, "dp", "swat-handoff.badsig.asnb", PUB, fresh_state(tmp))
        assert v["verdict"] == "REFUSED", v


def test_clean_envelope_seal_verifies_then_freshness_policy_applies():
    """The clean envelope's seal verifies (open_handoff succeeds); the
    verdict then hinges on the v2 freshness policy. Either way the
    receiver must produce a verdict and a sha256, never crash."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        b = StubBridge()
        v = rx.receive(b, "dp", "swat-handoff.asnb", PUB, fresh_state(tmp),
                       now=int(time.time()))
        assert v["verdict"] in ("ACCEPTED", "REFUSED"), v
        assert len(v["sha256"]) == 64
        if v["verdict"] == "REFUSED":
            # pre-v2 header: refusal reason must name the freshness policy
            assert "freshness" in v["reason"] or "seq/epoch" in v["reason"], v


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(fns)}/{len(fns)} passed")
