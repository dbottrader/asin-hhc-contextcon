"""Second-agent retrieval — ContextCon milestone 5a.

A different agent identity (default pal-2), in a fresh process, asks a
question cold. It does not load the fact cards from disk to answer: it
searches the shared Meko datapack, takes the top fact-card memory, checks
the card's sha256 footer against the canonical card bytes, and only then
answers — verbatim from the retrieved card. A verified card is promoted
into the shared store (memory_promote), which is the scope doc's rule:
verified facts get promoted after a seal/hash check, never before.

The local facts.json is used ONLY as the verification reference (the same
bytes the loader hashed), never as the answer source.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from meko_bridge.client import get_bridge  # noqa: E402

DP_DEFAULT = "490b56bf-b3f0-4c3a-b80c-5453ead2457d"
FACTS_JSON = os.path.expanduser("~/workspace/pocket-pal/facts.json")
FOOTER = re.compile(r"\[fact-card id=(\S+) sha256=([0-9a-f]{64}) source=pocket-pal/facts\.json\]")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--datapack", default=DP_DEFAULT)
    ap.add_argument("--agent", default="pal-2")
    args = ap.parse_args()

    bridge = get_bridge()
    # get_bridge builds the default identity; rebuild with ours.
    from meko_bridge.client import MekoBridge
    bridge = MekoBridge(agent_id=args.agent)
    if not bridge._api_key and not bridge._via_connector:
        print("bridge unplugged (set MEKO_VIA_CONNECTOR=1 or MEKO_API_KEY)")
        return 2

    hits = bridge.context_search(args.datapack, args.question)
    buckets = hits.get("results", hits) if isinstance(hits, dict) else {}
    memories = buckets.get("memory", []) if isinstance(buckets, dict) else []
    card_hit = None
    for m in memories:
        text = m.get("memory", "")
        fm = FOOTER.search(text)
        if fm:
            card_hit = (m, text, fm)
            break
    if not card_hit:
        print("no fact card in shared memory answers that — I don't know.")
        return 0
    m, text, fm = card_hit
    card_id, claimed = fm.group(1), fm.group(2)

    cards = {c["id"]: c for c in json.load(open(FACTS_JSON))["cards"]}
    card = cards.get(card_id)
    if card is None:
        print(f"REFUSED: card id {card_id} is not in the verified record.")
        return 1
    actual = hashlib.sha256(json.dumps(card, sort_keys=True).encode()).hexdigest()
    if actual != claimed:
        print(f"REFUSED: card {card_id} hash mismatch (footer {claimed[:12]}…, record {actual[:12]}…).")
        return 1

    print(f"[{args.agent}] retrieved card '{card_id}' from shared memory "
          f"(score {m.get('score', '?')}), hash verified against the record.")
    print(f"answer: {text.split(chr(10))[0]}")
    out = bridge.memory_promote(args.datapack, m["id"], agent_id=m.get("agent_id", "ace"))
    print(f"promoted into the shared store: {str(out)[:120]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
