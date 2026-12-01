"""Demo runner — "The refusal that taught everyone", in code.

Runs the full ContextCon loop:
  1. Agent A answers from a verified fact card and publishes the card's
     sealed handoff to the shared datapack.
  2. Agent B (fresh state) context-searches the datapack cold, pulls the
     envelope, verifies the seal locally, and ACCEPTS.
  3. A tampered copy is delivered; B REFUSES, and the refusal is logged
     as a decision trace.
  4. The clean envelope is replayed; B REFUSES again (seq rule) — memory
     plus durable receiver state means the same trick never works twice.

With MEKO_API_KEY set, this runs against the live Meko datapack.
Without it, it runs against an in-memory stand-in and says so loudly —
the seal, freshness, and refusal logic are the real code either way.

    python3 demo.py                 # offline stand-in run
    MEKO_API_KEY=... python3 demo.py --datapack asin-hhc-shared
"""

from __future__ import annotations

import argparse
import base64
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fleet"))
sys.path.insert(0, os.path.expanduser("~/workspace/asinmcp"))

import ed25519  # noqa: E402
import receiver as rx  # noqa: E402
import sender as tx  # noqa: E402


class MemBridge:
    """In-memory datapack stand-in (offline mode only)."""

    def __init__(self):
        self.artifacts, self.memories, self.traces = {}, [], []

    def artifact_put(self, dp, name, content):
        self.artifacts[name] = content
        return {"ok": True}

    def artifact_get(self, dp, name):
        return {"content_b64": self.artifacts[name]}

    def memory_add(self, dp, content, **kw):
        self.memories.append(content)
        return {"id": f"mem_{len(self.memories)}"}

    def context_search(self, dp, query):
        q = query.lower()
        return {"memories": [m for m in self.memories if any(w in m.lower() for w in q.split())]}

    def conversation_create(self, dp, **kw):
        return {"id": "demo-conversation"}

    def log_trace(self, dp, conv, trace):
        self.traces.append(trace)
        return {"ok": True}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--datapack", default="asin-hhc-shared")
    args = ap.parse_args()

    live = bool(os.environ.get("MEKO_API_KEY")) or os.environ.get("MEKO_VIA_CONNECTOR") == "1"
    conv = "demo"
    if live:
        from meko_bridge.client import MekoBridge
        bridge = MekoBridge()
        if len(args.datapack) != 36 or args.datapack.count("-") != 4:
            for d in bridge.list_datapacks():
                if d.get("datapack_name") == args.datapack:
                    args.datapack = d["datapack_id"]
                    break
        conv = bridge.ensure_conversation(args.datapack)
        print("LIVE MODE — real Meko datapack:", args.datapack)
    else:
        bridge = MemBridge()
        print("OFFLINE MODE — in-memory datapack stand-in (no MEKO_API_KEY).")
        print("Seal, freshness, and refusal logic below are the production code.\n")

    # Ephemeral demo keypair: the demo signs with its own key, never a fleet key.
    seed = bytes(range(32))
    pub_hex = ed25519.pubkey_from_seed(seed).hex()

    with tempfile.TemporaryDirectory() as tmp:
        seq_file = os.path.join(tmp, "sender.seq.json")
        state = rx.ReceiverState(os.path.join(tmp, "receiver-state.json"))

        print("1) Agent A seals a verified fact and publishes it to shared memory…")
        sent = tx.send(bridge, args.datapack,
                       {"sender": "agent-a", "recipient": "agent-b",
                        "subject": "verified fact handoff",
                        "body": "Quest 001 closed with two independent seals, both 78/78."},
                       seed.hex(), seq_file)
        print(f"   artifact {sent['artifact']} · sha256 {sent['sha256'][:16]}… · seq {sent['seq']}")

        print("2) Agent B searches shared memory cold, verifies the seal, accepts…")
        hits = rx.search_context(bridge, args.datapack, "Quest 001 seals")
        buckets = hits.get("results", hits) if isinstance(hits, dict) else {}
        n_hits = sum(len(v) for v in buckets.values() if isinstance(v, list)) if isinstance(buckets, dict) else 0
        print(f"   context_search returned {n_hits} hit(s) across sources")
        v = rx.receive(bridge, args.datapack, sent["artifact"], pub_hex, state,
                       conversation_id=conv)
        print(f"   verdict: {v['verdict']} (seq {v.get('seq')})")

        print("3) The same envelope, tampered in transit, is delivered…")
        raw = bytearray(base64.b64decode(bridge.artifact_get(args.datapack, sent["artifact"])["content_b64"]))
        raw[-30] ^= 0xFF
        bridge.artifact_put(args.datapack, "tampered.asnb", base64.b64encode(bytes(raw)).decode())
        v = rx.receive(bridge, args.datapack, "tampered.asnb", pub_hex, state,
                       conversation_id=conv)
        print(f"   verdict: {v['verdict']} — {v.get('reason', '')[:80]}")

        print("4) The clean envelope is replayed…")
        v = rx.receive(bridge, args.datapack, sent["artifact"], pub_hex, state,
                       conversation_id=conv)
        print(f"   verdict: {v['verdict']} — {v.get('reason', '')[:80]}")

        print("\nEvery verdict above was written back as a decision trace.")
        print("Shared memory tells you what the agents remember —")
        print("the seal tells you whether to believe it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
