"""Register the fact-card store — ContextCon retrieval repair.

Why this exists: as the datapack grew (claims, traces, seat cards,
chatter), semantic search stopped reliably surfacing the original fact
cards in its top hits — a fresh agent asking a plain question could no
longer find the card that answers it. Search ranking drifts; an index
does not.

This script stores the 18 verified fact cards as fresh memories under
the loader's seat, captures the UUID Meko returns for each, and writes
ONE index memory mapping card id -> memory UUID. Retrievers read the
index, fetch the card by id, and hash-verify it before answering. The
index is a catalog, not a source: the hash check is still the gate.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from meko_bridge.client import MekoBridge  # noqa: E402

DP = "490b56bf-b3f0-4c3a-b80c-5453ead2457d"
FACTS_JSON = os.path.expanduser("~/workspace/pocket-pal/facts.json")


def main() -> int:
    bridge = MekoBridge(agent_id="ace")
    if not bridge._api_key and not bridge._via_connector:
        print("bridge unplugged (set MEKO_VIA_CONNECTOR=1 or MEKO_API_KEY)")
        return 2
    cards = json.load(open(FACTS_JSON))["cards"]
    mapping = {}
    for card in cards:
        canonical = json.dumps(card, sort_keys=True).encode()
        digest = hashlib.sha256(canonical).hexdigest()
        text = (f"{card['fact']}\n"
                f"[fact-card id={card['id']} sha256={digest} "
                f"source=pocket-pal/facts.json]")
        out = bridge.memory_add(DP, text)
        rows = out.get("results", []) if isinstance(out, dict) else []
        if not rows or "id" not in rows[0]:
            print(f"FAILED to register {card['id']}: {str(out)[:160]}")
            return 1
        mapping[card["id"]] = rows[0]["id"]
        print(f"registered {card['id']}: {rows[0]['id']}")
    index_text = ("Fact card index v1 (canonical card store, registered "
                  "2026-12-01): fetch a card by its memory UUID, then "
                  "verify the sha256 in its footer before believing it. "
                  + " ".join(f"{k}={v}" for k, v in sorted(mapping.items())))
    out = bridge.memory_add(DP, index_text)
    rows = out.get("results", []) if isinstance(out, dict) else []
    print(f"index memory: {rows[0]['id'] if rows else 'UNKNOWN'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
