"""Fact card index v2 — resolve every card's LIVE memory id by search,
verify each id with a by-id fetch, and only then publish the index.

v1 trusted memory_add's returned ids; several silently stopped
resolving (dedup/merge on the server side). v2 trusts only ids that
were fetched back successfully in this same run.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from meko_bridge.client import MekoBridge  # noqa: E402
import truth_api  # noqa: E402  (DP + fetch_ledger-free helpers only)

DP = truth_api.DP


def main() -> int:
    bridge = MekoBridge(agent_id="ace")
    cid = bridge.ensure_conversation(DP)
    facts = None
    for p in (os.path.expanduser("~/workspace/pocket-pal/facts.json"),):
        raw = json.load(open(p))["cards"]
        facts = [{"id": c["id"], "text": c.get("text") or c.get("fact", "")} for c in raw]
    resolved, missing = {}, []
    for card in facts:
        probe = card["text"][:60]
        hits = bridge.context_search(DP, probe)
        buckets = hits.get("results", hits) if isinstance(hits, dict) else {}
        rows = buckets.get("memory", []) if isinstance(buckets, dict) else []
        found = None
        for row in rows:
            text = row.get("memory", "")
            mid = row.get("id") or row.get("memory_id")
            if mid and text.startswith(card["text"][:40]):
                raw = bridge.tool_json("memory_get_by_id",
                                       {"conversation_id": cid, "memory_id": mid})
                mem = raw.get("memory")
                t = mem if isinstance(mem, str) else (
                    (mem.get("data") or mem.get("memory") or "") if isinstance(mem, dict) else "")
                if t.startswith(card["text"][:40]):
                    found = mid
                    break
        if not found:
            # Re-register the card fresh, then verify the returned id by
            # fetching it back in this same run.
            digest = hashlib.sha256(card["text"].encode()).hexdigest()
            full = (f'{card["text"]}\n[fact-card id={card["id"]} sha256={digest} '
                    f'source=pocket-pal/facts.json]')
            out = bridge.memory_add(DP, full)
            rid = out.get("results", [{}])[0].get("id") if isinstance(out, dict) else None
            if rid:
                raw = bridge.tool_json("memory_get_by_id",
                                       {"conversation_id": cid, "memory_id": rid})
                mem = raw.get("memory")
                t = mem if isinstance(mem, str) else (
                    (mem.get("data") or mem.get("memory") or "") if isinstance(mem, dict) else "")
                if t.startswith(card["text"][:40]):
                    found = rid
        if found:
            resolved[card["id"]] = found
        else:
            missing.append(card["id"])
    print(f"resolved {len(resolved)}/{len(facts)}; missing: {missing}")
    if missing:
        print("NOT publishing a partial index")
        return 1
    body = " ".join(f"{k}={v}" for k, v in sorted(resolved.items()))
    text = (f"Fact card index v2 (canonical card store, verified by fetch-back "
            f"2026-12-01): fetch a card by its memory UUID, then verify the "
            f"sha256 in its footer before believing it. {body}")
    out = bridge.memory_add(DP, text)
    rid = out.get("results", [{}])[0].get("id") if isinstance(out, dict) else None
    print("index v2 memory id:", rid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
