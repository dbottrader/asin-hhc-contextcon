"""End-to-end offline integration: sender -> (stub Meko) -> receiver.

Proves the ACCEPT path with a freshly sealed v2 envelope, and the replay
path: the same envelope delivered twice must be REFUSED the second time
(seq not greater than last accepted). Uses an ephemeral demo keypair;
no real fleet keys are touched.
"""

import base64
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.expanduser("~/workspace/asinmcp"))

import ed25519  # noqa: E402  (asinmcp's vendored module)
import receiver as rx  # noqa: E402
import sender as tx  # noqa: E402


class MemBridge:
    """In-memory stand-in for the Meko datapack."""

    def __init__(self):
        self.artifacts = {}
        self.memories = []
        self.traces = []

    def artifact_put(self, dp, name, content):
        self.artifacts[name] = content
        return {"ok": True}

    def artifact_get(self, dp, name):
        return {"content_b64": self.artifacts[name]}

    def memory_add(self, dp, content, **kw):
        self.memories.append(content)
        return {"id": f"mem_{len(self.memories)}"}

    def context_search(self, dp, query):
        hits = [m for m in self.memories if query.split()[0].lower() in m.lower()]
        return {"memories": hits}

    def log_trace(self, dp, conv, trace):
        self.traces.append(trace)
        return {"ok": True}


def test_accept_then_replay_refused():
    seed = bytes(range(32))
    seed_hex = seed.hex()
    pub_hex = ed25519.pubkey_from_seed(seed).hex()
    with tempfile.TemporaryDirectory() as tmp:
        bridge = MemBridge()
        seq_file = os.path.join(tmp, "sender.seq.json")
        payload = {"sender": "agent-a", "recipient": "agent-b",
                   "subject": "verified fact handoff",
                   "body": "Quest 001 closed with two independent seals, both 78/78."}
        sent = tx.send(bridge, "dp", payload, seed_hex, seq_file)
        assert bridge.memories, "sender must leave a findable memory entry"

        state = rx.ReceiverState(os.path.join(tmp, "receiver-state.json"))
        v1 = rx.receive(bridge, "dp", sent["artifact"], pub_hex, state,
                        conversation_id="demo")
        assert v1["verdict"] == "ACCEPTED", v1
        assert v1["seq"] == sent["seq"]

        # durable state: a fresh ReceiverState over the same file still
        # knows the seq, so the replay is refused even after a restart
        state2 = rx.ReceiverState(os.path.join(tmp, "receiver-state.json"))
        v2 = rx.receive(bridge, "dp", sent["artifact"], pub_hex, state2)
        assert v2["verdict"] == "REFUSED", v2
        assert "replay" in v2["reason"], v2


if __name__ == "__main__":
    test_accept_then_replay_refused()
    print("PASS test_accept_then_replay_refused")
    print("1/1 passed")
