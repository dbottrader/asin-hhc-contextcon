"""Audit view — ContextCon milestone 5b (Receipt Reader, Meko mode).

Given a claim, line up the two trails:

- Meko's trail: the shared-memory hits (what the agents knew, with
  relevance scores) and the decision traces logged as conversation
  messages (what they decided, and why).
- The mesh ledger's trail: the signed, hash-chained entries that mention
  the same identifiers (escrow ids, hashes) — proof it happened.

The view reports AGREE when every identifier the memory side asserts is
backed by a ledger entry, and prints both trails either way. It never
edits either side.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from meko_bridge.client import MekoBridge  # noqa: E402

DP_DEFAULT = "490b56bf-b3f0-4c3a-b80c-5453ead2457d"
LEDGER_URL = "http://127.0.0.1:8220/ledger"
ESCROW_RE = re.compile(r"esc_[0-9a-f]{12}")
HASH_RE = re.compile(r"\b[0-9a-f]{64}\b")


def fetch_ledger() -> list[dict]:
    entries, since = [], 0
    while True:
        with urllib.request.urlopen(f"{LEDGER_URL}?since={since}", timeout=10) as r:
            page = json.load(r)["entries"]
        if not page:
            return entries
        entries.extend(page)
        since = page[-1]["seq"]
        if len(page) < 200:
            return entries


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("claim")
    ap.add_argument("--datapack", default=DP_DEFAULT)
    args = ap.parse_args()

    bridge = MekoBridge(agent_id="receipt-reader")
    if not bridge._api_key and not bridge._via_connector:
        print("bridge unplugged (set MEKO_VIA_CONNECTOR=1 or MEKO_API_KEY)")
        return 2

    print(f"claim: {args.claim}\n")
    hits = bridge.context_search(args.datapack, args.claim)
    buckets = hits.get("results", hits) if isinstance(hits, dict) else {}
    memories = buckets.get("memory", []) if isinstance(buckets, dict) else []
    # The checkable assertions live on the verified fact cards. If the
    # claim search's top hits are discussion about the claim (claims,
    # traces, chatter) rather than the card itself, run a second,
    # narrower search so the card is in the pool before judging.
    if not any("[fact-card id=" in m.get("memory", "") for m in memories):
        hits2 = bridge.context_search(args.datapack, "fact card " + args.claim)
        buckets2 = hits2.get("results", hits2) if isinstance(hits2, dict) else {}
        extra = buckets2.get("memory", []) if isinstance(buckets2, dict) else []
        seen = {m.get("memory", "") for m in memories}
        memories = memories + [m for m in extra if m.get("memory", "") not in seen]
    print(f"MEKO TRAIL — {len(memories)} memory hit(s):")
    memory_text = ""
    for m in memories[:5]:
        text = m.get("memory", "")
        print(f"  · score {m.get('score', '?')} [{m.get('agent_id', '?')}] {text.splitlines()[0][:110]}")
    # Assertion checks run over the fact cards first, then everything.
    cards = [m.get("memory", "") for m in memories if "[fact-card id=" in m.get("memory", "")]
    memory_text = "\n".join(cards + [m.get("memory", "") for m in memories])

    traces = []
    thits = bridge.memory_search(args.datapack, "Decision trace verdict")
    tlist = thits.get("results", thits) if isinstance(thits, dict) else thits
    for m in (tlist or []):
        text = m.get("memory", "")
        if text.startswith("Decision trace: "):
            try:
                verdict = json.loads(text[len("Decision trace: "):])
            except Exception:
                continue
            if isinstance(verdict, dict) and "verdict" in verdict:
                traces.append(verdict)
    print(f"\nMEKO TRAIL — {len(traces)} decision trace(s) on record:")
    for t in traces[:8]:
        print(f"  · {t.get('verdict')} {t.get('artifact', '')} {t.get('reason', '')[:70]}")

    escrows = sorted(set(ESCROW_RE.findall(memory_text)))
    ledger = fetch_ledger()
    print(f"\nLEDGER TRAIL — {len(ledger)} entries scanned:")
    backed = {}
    for e in ledger:
        blob = json.dumps(e)
        for esc in escrows:
            if esc in blob:
                backed.setdefault(esc, []).append(e)
                print(f"  · seq {e['seq']} {e['kind']} actor {e['actor'][:18]}… -> {esc}")
    if escrows:
        print(f"identifiers asserted by memory: escrows {escrows}")
        if all(esc in backed for esc in escrows):
            print("\nverdict: AGREE — every escrow the memory asserts is backed by a signed ledger entry.")
            return 0
        print("\nverdict: DISAGREE — some asserted escrows have no ledger entry.")
        return 1
    # No explicit ids in the hits: cross-check the card's structured
    # assertion (N escrows funded at P HHC each) against the ledger.
    am = re.search(r"(\d+|two|three|four) escrows? (?:were )?funded at ([0-9.]+) HHC each", memory_text)
    if am:
        words = {"two": 2, "three": 3, "four": 4}
        want_n = int(am.group(1)) if am.group(1).isdigit() else words[am.group(1)]
        want_p = float(am.group(2))
        funded = [e for e in ledger if e["kind"] == "hhc_escrow_funded"
                  and json.loads(e["payload"]).get("price") == want_p]
        print(f"memory asserts: {want_n} escrows funded at {want_p} HHC each")
        print(f"ledger shows: {len(funded)} hhc_escrow_funded entries at {want_p} HHC "
              f"(seq {[e['seq'] for e in funded]})")
        if len(funded) >= want_n:
            print("\nverdict: AGREE — the ledger backs the memory's escrow assertion.")
            return 0
        print("\nverdict: DISAGREE — the ledger does not back the assertion.")
        return 1
    print("\nverdict: NO CHECKABLE ASSERTION in the memory hits.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
