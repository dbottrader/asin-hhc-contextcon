"""Receipt Reader API — check an agent's claim against the record.

The memo version: "Here's an AI-generated claim — check it against the
proof board." This is that API. POST a claim; it lines up the two trails
that can settle it:

- the shared-memory trail (Meko): what the agents recorded, with the
  verified fact cards preferred over chatter, and
- the ledger trail (mesh): the signed, hash-chained entries.

Verdict: AGREE when the ledger backs the memory's checkable assertion,
DISAGREE when it contradicts it, NO_CHECKABLE_ASSERTION when the claim
carries nothing the record can settle. The service never edits either
side. Stdlib only; run it anywhere the datapack and ledger are reachable.

  POST /verify  {"claim": "Quest 001 escrows funded settlement"}
  GET  /health
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(__file__))
from meko_bridge.client import MekoBridge  # noqa: E402

DP = "490b56bf-b3f0-4c3a-b80c-5453ead2457d"
LEDGER_URL = os.environ.get("LEDGER_URL", "http://127.0.0.1:8220/ledger")
ESCROW_RE = re.compile(r"esc_[0-9a-f]{12}")
ASSERT_RE = re.compile(r"(\d+|two|three|four) escrows? (?:were )?funded at ([0-9.]+) HHC each")


FACTS_PATHS = [os.path.join(os.path.dirname(__file__), "data", "facts.json"),
               os.path.expanduser("~/workspace/pocket-pal/facts.json")]
STOP = {"what", "when", "did", "does", "is", "are", "the", "and", "who", "how",
        "why", "can", "was", "were", "it", "in", "on", "of", "a", "an", "that",
        "this", "with", "for"}


def _index_map(bridge):
    cid = bridge.ensure_conversation(DP)
    for page in (1, 2, 3):
        rows = bridge.tool_json("memory_get_all",
                                {"conversation_id": cid, "datapack_id": DP,
                                 "agent_id": "ace", "page": page}).get("memories", [])
        if not rows:
            break
        for row in rows:
            t = row.get("data", "") or row.get("memory", "")
            if t.startswith("Fact card index"):
                pairs = re.findall(r"(\S+)=([0-9a-f-]{36})", t)
                if pairs:
                    return dict(pairs)
    return {}


def fetch_top_cards(bridge, claim, n=4):
    """Rank fact cards locally; fetch the top n by UUID from the index and
    return their verified texts joined. Search ranking drifts; the index
    plus local ranking does not."""
    facts = None
    for p in FACTS_PATHS:
        if os.path.exists(p):
            raw = json.load(open(p))["cards"]
            facts = [{"id": c["id"], "text": c.get("text") or c.get("fact", "")}
                     for c in raw]
            break
    if not facts:
        return ""
    toks = lambda t: [w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in STOP]
    import math
    df = {}
    for c in facts:
        for w in set(toks(c["text"])):
            df[w] = df.get(w, 0) + 1
    idf = {w: math.log((len(facts) + 1) / (v + 0.5)) for w, v in df.items()}
    q = toks(claim)
    scored = []
    for c in facts:
        ct = toks(c["text"])
        s = sum(idf.get(w, 0.0) for w in q if w in ct)
        if all(w in q for w in c["id"].split("-")) or c["id"] in claim.lower():
            s += 3.0
        scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    index = _index_map(bridge)
    cid = bridge.ensure_conversation(DP)
    out = []
    for _, c in scored[:n]:
        uuid = index.get(c["id"])
        if not uuid:
            continue
        mem = bridge.tool_json("memory_get_by_id",
                               {"conversation_id": cid,
                                "memory_id": uuid}).get("memory", {})
        text = mem if isinstance(mem, str) else (mem.get("data") or mem.get("memory") or "")
        if text.startswith(c["text"][:40]):
            out.append(text)
    return "\n".join(out)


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


def check_claim(bridge: MekoBridge, claim: str) -> dict:
    hits = bridge.context_search(DP, claim)
    buckets = hits.get("results", hits) if isinstance(hits, dict) else {}
    memories = buckets.get("memory", []) if isinstance(buckets, dict) else []
    if not any("[fact-card id=" in m.get("memory", "") for m in memories):
        hits2 = bridge.context_search(DP, "fact card " + claim)
        b2 = hits2.get("results", hits2) if isinstance(hits2, dict) else {}
        extra = b2.get("memory", []) if isinstance(b2, dict) else []
        seen = {m.get("memory", "") for m in memories}
        memories = memories + [m for m in extra if m.get("memory", "") not in seen]
    cards = [m.get("memory", "") for m in memories if "[fact-card id=" in m.get("memory", "")]
    memory_text = "\n".join(cards + [m.get("memory", "") for m in memories])
    trail = [{"score": m.get("score"), "agent_id": m.get("agent_id"),
              "text": m.get("memory", "").splitlines()[0][:160]} for m in memories[:5]]
    ledger = fetch_ledger()
    out = {"claim": claim, "memory_trail": trail,
           "ledger_entries_scanned": len(ledger)}

    # Polarity: if the caller's claim contradicts the record on whether
    # the escrows were claimed, that is a disagreement regardless of the
    # funding numbers (the quest desk's rule, applied to API claims).
    claim_says_claimed = bool(re.search(r"escrows? (were|was) claimed|paid out", claim))
    card_text = "\n".join(cards)
    if claim_says_claimed and "no claims" not in card_text:
        fetched = fetch_top_cards(bridge, claim)
        if fetched:
            card_text = fetched + "\n" + card_text
    if claim_says_claimed and ("no claims" in card_text or "received no claims" in card_text):
        out["assertion"] = {"polarity": "claim says escrows were claimed and paid out; "
                            "the verified record says they received no claims"}
        out["verdict"] = "DISAGREE"
        return out
    escrows = sorted(set(ESCROW_RE.findall(memory_text)))
    if escrows:
        backed = [e["seq"] for e in ledger if any(s in json.dumps(e) for s in escrows)]
        out["assertion"] = {"escrow_ids": escrows, "backed_by_ledger_seq": backed}
        out["verdict"] = "AGREE" if backed else "DISAGREE"
        return out
    am = ASSERT_RE.search(memory_text)
    if am:
        words = {"two": 2, "three": 3, "four": 4}
        want_n = int(am.group(1)) if am.group(1).isdigit() else words[am.group(1)]
        want_p = float(am.group(2))
        funded = [e["seq"] for e in ledger if e["kind"] == "hhc_escrow_funded"
                  and json.loads(e["payload"]).get("price") == want_p]
        out["assertion"] = {"escrows_funded_at": want_p, "count_claimed": want_n,
                            "ledger_funded_entries": funded}
        out["verdict"] = "AGREE" if len(funded) >= want_n else "DISAGREE"
        return out
    out["verdict"] = "NO_CHECKABLE_ASSERTION"
    return out


class Handler(BaseHTTPRequestHandler):
    bridge = None

    def _json(self, code, obj):
        body = json.dumps(obj, indent=1).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            try:
                n = len(fetch_ledger())
                self._json(200, {"ok": True, "ledger_entries": n, "datapack": DP})
            except Exception as e:
                self._json(503, {"ok": False, "error": str(e)[:120]})
        else:
            self._json(404, {"error": "POST /verify with {\"claim\": \"...\"}"})

    def do_POST(self):
        if self.path != "/verify":
            return self._json(404, {"error": "unknown route"})
        try:
            length = int(self.headers.get("content-length", 0))
            claim = json.loads(self.rfile.read(length) or b"{}").get("claim", "")
            if not claim:
                return self._json(400, {"error": "claim is required"})
            self._json(200, check_claim(self.bridge, claim))
        except Exception as e:
            self._json(500, {"error": str(e)[:200]})

    def log_message(self, *a):
        pass


def main() -> int:
    port = int(os.environ.get("TRUTH_API_PORT", "8320"))
    bridge = MekoBridge(agent_id="ace")  # reads run as the card-owning seat; by-id fetches are owner-scoped
    if not bridge._api_key and not bridge._via_connector:
        print("bridge unplugged (set MEKO_VIA_CONNECTOR=1 or MEKO_API_KEY)")
        return 2
    Handler.bridge = bridge
    print(f"Receipt Reader API on :{port} — POST /verify, GET /health")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
