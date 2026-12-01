"""Pocket Pal node mode — the Pal's seat on the shared datapack.

The browser Pal holds no API key, by design: it seals every turn on-device
with its own keypair and works offline. Node mode is the sync companion:

- ingest: a sealed Pal turn (PAL-SEAL-1, produced by Pal's own seal core)
  is stored in the datapack as an artifact under the pal seat, with a
  trace memory carrying the turn's hash and the cards it used. The node's
  pubkey is registered on the pal seat card so any seat can verify a turn.
- ask: a fresh instance answers from shared memory (the second-agent
  path): search, hash-check the fact card, answer verbatim. The Pal does
  not re-derive what the record already settled.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from meko_bridge.client import MekoBridge  # noqa: E402

DP = "490b56bf-b3f0-4c3a-b80c-5453ead2457d"


def ingest(path: str) -> dict:
    doc = json.load(open(path))
    env = doc["envelope"]
    raw = json.dumps(env, sort_keys=True).encode()
    digest = hashlib.sha256(raw).hexdigest()
    bridge = MekoBridge(agent_id="pal")
    name = f"pal-turn-{env['header']['seq']:04d}-{digest[:12]}.json"
    bridge.artifact_put(DP, name, base64.b64encode(raw).decode())
    bridge.memory_add(
        DP, f"Pocket Pal sealed turn: seq {env['header']['seq']}, "
            f"cards used {env['header'].get('cards')}, envelope sha256 "
            f"{env.get('sha256')}, artifact '{name}' (sha256={digest}). "
            f"The turn was sealed on-device by the Pal's own key; verify "
            f"against the pubkey on the pal seat card before quoting it.")
    bridge.memory_add(
        DP, f"Pocket Pal node pubkey registration: this node's Pal key is "
            f"{json.dumps(doc['pubkey_jwk'])} (alg {doc['alg']}). Turns "
            f"sealed by this key verify against it. Registered by pal_node "
            f"ingest; the browser Pal's own device key is separate.")
    print(f"ingested {name} (sha256 {digest[:16]}…), pubkey registered")
    return {"artifact": name, "sha256": digest}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "ingest":
        ingest(sys.argv[2])
    else:
        print("usage: pal_node.py ingest <turn.json>  (ask: see second_agent.py --agent pal-2)")
