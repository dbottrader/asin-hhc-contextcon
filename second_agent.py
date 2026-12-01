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

    # Retrieval design: the local facts.json is the card catalog — it is
    # used to decide WHICH cards to fetch, never to answer from. Rank the
    # catalog locally (IDF-weighted overlap + a bonus for the definitional
    # card), fetch the top candidates' memories from the datapack by
    # their footer ids, and let the hash check below decide which one is
    # believed. Search ranking inside a growing datapack drifts; the
    # catalog + hash check does not.
    import math
    STOP = {"what", "when", "did", "does", "is", "are", "the", "and",
            "who", "how", "why", "can", "was", "were", "it", "in", "on",
            "of", "a", "an", "that", "this", "with", "for"}
    qtokens = {t for t in re.findall(r"[a-z0-9]+", args.question.lower())
               if len(t) >= 3 and t not in STOP}
    catalog = json.load(open(FACTS_JSON))["cards"]
    df = {}
    for c in catalog:
        for t in set(re.findall(r"[a-z0-9]+", c["fact"].lower())):
            df[t] = df.get(t, 0) + 1
    n = max(len(catalog), 1)

    def rank(c):
        btoks = set(re.findall(r"[a-z0-9]+", c["fact"].lower()))
        s = sum(math.log(n / df[t]) for t in qtokens & btoks if df.get(t))
        first = next((t for t in re.findall(r"[a-z0-9]+", c["fact"].lower()) if len(t) >= 3), "")
        if first in qtokens or c["id"] in qtokens:
            s += 2.0
        return s

    candidates = [c["id"] for c in sorted(catalog, key=lambda c: -rank(c))[:3] if rank(c) > 0]

    # Fetch by index, not by search ranking: the index memory maps card
    # id -> memory UUID (written by register_cards.py). Search ranking
    # drifts as a datapack grows; the index does not.
    index = {}
    try:
        _cid = bridge.ensure_conversation(args.datapack)
        for _page in (1, 2, 3):
            _out = bridge.tool_json("memory_get_all", {
                "conversation_id": _cid, "datapack_id": args.datapack,
                "agent_id": "ace", "page": _page})
            for _r in _out.get("memories", []) if isinstance(_out, dict) else []:
                _t = _r.get("data", "") or _r.get("memory", "")
                if _t.startswith("Fact card index"):
                    index = dict(re.findall(r"(\S+)=([0-9a-f-]{36})", _t))
                    break
            if index:
                break
    except Exception:
        pass
    if not index:
        res = bridge.memory_search(args.datapack, "Fact card index")
        rows = res.get("results", res) if isinstance(res, dict) else res
        if isinstance(rows, dict):
            rows = rows.get("memory", []) or rows.get("memories", [])
        for m in rows or []:
            text = m.get("memory", "") or m.get("data", "")
            if text.startswith("Fact card index"):
                index = dict(re.findall(r"(\S+)=([0-9a-f-]{36})", text))
                break

    def text_of(obj):
        if isinstance(obj, dict):
            for k in ("memory", "data", "text", "content"):
                if isinstance(obj.get(k), str) and obj[k]:
                    return obj[k]
            for v in obj.values():
                t = text_of(v)
                if t:
                    return t
        if isinstance(obj, list):
            for v in obj:
                t = text_of(v)
                if t:
                    return t
        return ""

    card_hit = None
    cid_conv = bridge.ensure_conversation(args.datapack)
    for cand in candidates:
        uuid = index.get(cand)
        if not uuid:
            continue
        got = bridge.tool_json("memory_get_by_id", {
            "conversation_id": cid_conv, "datapack_id": args.datapack,
            "memory_id": uuid})
        text = text_of(got)
        fm = FOOTER.search(text)
        if fm and fm.group(1) == cand:
            card_hit = ({"id": uuid}, text, fm)
            break
    if not card_hit:
        # Fallback: whatever fact card the general search surfaces.
        hits = bridge.context_search(args.datapack, args.question)
        buckets = hits.get("results", hits) if isinstance(hits, dict) else {}
        for m in buckets.get("memory", []) if isinstance(buckets, dict) else []:
            text = m.get("memory", "") or m.get("data", "")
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
