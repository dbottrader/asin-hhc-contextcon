# Shared Memory You Can Verify

**ContextCon: Remember Everything — Team ASIN-HHC**
Theme: *Show Your Work* (auditability)

AI agents that share memory have a trust problem: a shared datapack will
happily serve a memory that was tampered with, forged, or replayed, and
every agent downstream will act on it as fact. This project keeps Meko as
the shared context layer — and refuses to believe it without proof.

## The demo: "The refusal that taught everyone"

1. **Agent A** answers a question from a verified fact card and publishes
   a *sealed handoff* of that fact to the shared Meko datapack
   (artifact + memory entry a cold agent can find by search).
2. **Agent B**, starting with no local knowledge, context-searches the
   datapack, retrieves the envelope, and verifies the Ed25519 seal
   locally before accepting the fact.
3. A **tampered** copy of the same envelope is delivered. B refuses it —
   and the refusal is written back to the datapack as a decision trace,
   so every other agent can learn from it.
4. The clean envelope is **replayed**. B refuses again: durable
   per-signer sequence state means the same envelope never works twice.

Run it (offline stand-in mode, no key needed):

```
python3 demo.py
```

## Status: live on Meko since 2026-12-01

This is not a mockup. The datapack `asin-hhc-shared` on Meko Cloud holds
the loaded record (18 fact-card memories, the sealed envelopes as
artifacts, the protocol docs indexed in the knowledge base), and every
flow in this repo has been run against it live:

- the loader filled the datapack and retrieval was verified (a retrieved
  envelope came back byte-identical and its seal verified locally);
- the demo loop ran live: publish, cold accept, tampered refuse, replay
  refuse, verdicts logged as decision traces;
- a second agent identity retrieved a fact card cold, hash-checked it,
  answered from it, and promoted it into the shared store;
- the fleet seats are registered on the datapack, and a handoff signed
  with the operator seat's real fleet key (sequence 8 on the fleet's
  durable counter) was accepted by another seat;
- the audit view lined Meko's traces up against the mesh ledger's 800
  signed entries and the two trails agreed;
- a QUEST verification desk accepted a true claim and refused a false
  one against the record, on the record.

## Setup

1. Create a free Meko account at cloud.mekodata.ai and an API key
   (Settings -> API keys). Create a datapack.
2. Put the key in your environment as `MEKO_API_KEY`, or use the
   connector mode described in `meko_bridge/client.py` (the key stays in
   secure storage and never enters the process).
3. `python3 loader.py --datapack <your-datapack-name>` loads the record
   from `data/`.
4. `python3 demo.py --datapack <your-datapack-name>` runs the full loop
   live. Without a key it runs the offline stand-in so the seal,
   freshness, and refusal logic can be exercised anywhere.

Tests: `python3 tests/test_client.py`, `python3 tests/test_receiver.py`,
`python3 tests/test_e2e_offline.py` — all offline.

With a Meko API key it runs against the live datapack:

```
MEKO_API_KEY=... python3 demo.py --datapack asin-hhc-shared
```

## Architecture

- **Meko is the memory layer only.** Datapacks hold fact-card memories,
  conversation history, decision traces, and sealed-envelope artifacts.
  Retrieval is hybrid search with relevance scores via the Meko MCP
  endpoint (`meko_bridge/`, a hand-rolled JSON-RPC client — no SDK).
- **The seal is the source of truth.** Envelopes are ASNB binary records
  with a glyph-state header (v1.2.0): sequence number and epoch inside
  the signed preimage, SHA-256 trailer, Ed25519 signature. Verification
  is local and fail-closed; Meko never gets a vote on authenticity.
- **Receivers keep durable state.** `receiver.py` records the last
  accepted sequence per signer in an atomically-written state file, so
  replay protection survives restarts.
- **Every verdict becomes shared memory.** Acceptances and refusals are
  logged as decision traces in the datapack — the audit trail is itself
  part of the shared context.

## Receipt Reader API (`truth_api.py`)

The audit view as a product: POST a claim, get a verdict with both trails.

```bash
MEKO_VIA_CONNECTOR=1 python3 truth_api.py   # :8320 (TRUTH_API_PORT to change)
curl -X POST localhost:8320/verify -d '{"claim": "Quest 001 escrows funded settlement"}'
# -> {"verdict": "AGREE", "assertion": {"escrows_funded_at": 5.0, "count_claimed": 2,
#      "ledger_funded_entries": [223, 796, 797]}, "ledger_entries_scanned": 800, ...}
curl -X POST localhost:8320/verify -d '{"claim": "Quest 001 escrows were claimed and paid out"}'
# -> {"verdict": "DISAGREE", "assertion": {"polarity": "claim says escrows were claimed
#      and paid out; the verified record says they received no claims"}, ...}
```

Verdicts: `AGREE` when the signed ledger backs the record's checkable
assertion, `DISAGREE` when it contradicts it (including claim/record
polarity), `NO_CHECKABLE_ASSERTION` when the claim carries nothing the
record can settle. Stdlib only; runs anywhere the datapack and a ledger
are reachable.

**Index v2 note:** `register_cards2.py` rebuilds the fact-card index by
resolving each card's live memory id through search and *verifying it by
fetching it back* before publishing. Index v1 trusted `memory_add`'s
returned ids; several silently stopped resolving (server-side
dedup/merge), which is exactly the failure mode this project exists to
catch — memory, even ours, is not believed until it is re-fetched.

## Layout

- `meko_bridge/client.py` — MCP JSON-RPC client + datapack wrappers
- `loader.py` — loads the verified record (18 fact cards, 3 handoff
  artifacts, 3 protocol documents) into a datapack; dry-run by default
- `sender.py` — seals a fresh v2 envelope and publishes it via Meko
- `receiver.py` — cold retrieval + local verification + verdict traces
- `demo.py` — the full story, runnable offline or live
- `tests/` — bridge (8), receiver (3), end-to-end accept/replay (1)

The sealing and verification core is the ASIN-HHC handoff protocol,
already proven in live agent-to-agent exchanges (LIVE-EXCHANGE-001/002);
this entry wires it into Meko as the shared memory layer.

## Honest limits

- Offline mode uses an in-memory datapack stand-in; the seal, freshness,
  and refusal logic are the production code either way.
- A seal proves *who signed a memory and that it wasn't altered* — not
  that the memory was true when written. Provenance of the fact cards
  comes from the verified public record they cite.
