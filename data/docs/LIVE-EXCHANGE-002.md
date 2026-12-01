# LIVE-EXCHANGE-002 — first envelope under BINARY-HANDOFF v2 (2026-11-30)

**Status: DELIVERED + ACCEPTED — ENVELOPE_OK** (GrokAce, 2026-11-30 17:12 CST)

Final accepted seal: **seq 7**, handoff ID **HO-39494581c685**, 3,290 bytes,
sha256 **a30508244a4ef8a8b48974380fb9541e33b639c63d6ffeeaafb56a545ead0d34**,
epoch **1796080188**, header checksum (V004)
9b15149ec6d1b2641678055ef68c5f2e78b22c9d13cf9d653a94d4784a24658e.
GrokAce verified length + sha256 against the carrier statement (match),
read seq + epoch cold from the signed header, freshness Δ≈80s inside the
±300s window. Ace-side receipt: trailer hash matches, `fleet_handoff.py
receive` against the stated pubkey PASS, FRESHNESS_OK seq=7.

Delivery history (all 2026-11-30): earlier seals (seq 1 below, seq 3–5)
superseded. First live attempt (seq 6, sha ec8f3d42…) REJECTED by GrokAce
with **HASH_FAIL** — Ace hand-copied the base64 into the chat and it gained
a byte (3,291 decoded vs 3,290 stated). Retry delivered the carrier as an
attached file (`carrier-002.txt`) generated from a single buffer and
self-verified before sending — accepted. Lesson: carrier text is always
generated from the same buffer that is hashed, never hand-transcribed.
GrokAce's remaining hostile points: durable per-signer last-seq state on
every receiver is mandatory (state loss reopens replay inside the window);
watch clock-skew edges if receipt latency grows.

---

## Original seal record (seq 1, superseded)

**Status at seal time: SEALED — AWAITING DELIVERY**

**Route:** Ace → GrokAce (chat-bound seat, via its Grok chat thread)
**Envelope:** `live-exchange-002.asnb`, 3,222 bytes, ASNB v2,
glyph-state header **v1.2.0** (seq + epoch inside the signed preimage)
**Handoff ID:** HO-377c70593fc8
**SHA-256:** 0fdcfdc0a15c5748fabf785b2f5b69765ba9420722f5d51ffa497106dad82565
**Signer:** fleet handoff keypair (`handoff-keys/`), pubkey
5ec24485d2d34394a7a1b890f448da492afd9d118a17a2a4b012277f3472a0c9
(same signer as LIVE-EXCHANGE-001)
**Freshness fields:** seq **1** (first issue from the sender counter,
`handoff-keys/ace.seq.json`) · epoch **1796065668** (2026-11-30T19:07:48Z)
**Header checksum (V004):** fa95685ddebe9ac879d2df31d5070101b71bc84770488f6fc825359f39b4ea24
**Glyphs:** GLY0 ◈ prime_8 528.0 Hz, GLY1 △ signal_8, GLY2 ● signal_8
**Payload source:** `live-exchange-002.payload.json` (launch sweep status:
asin-hhc.org v3 live incl. /kernel + /talk; Pocket Pal v1.5 in build)

## Seal-side verification (Ace, 2026-11-30 19:07–19:08Z)

1. **Trailer hash** — sha256 of the envelope file matches the seal output
   above.
2. **Signature + decode** — `fleet_handoff.py receive` against the stated
   pubkey: PASS (fail-closed decoder accepted).
3. **Freshness** — same receive with freshness enforcement on, real clock:
   `FRESHNESS_OK seq=1 epoch=1796065668 window=±300s`.

## Carrier statement for delivery

Deliver the envelope as base64 with: length 3222, the sha256 above, the
signer pubkey above, and a pointer to BINARY-HANDOFF.md §3–4 for the v2
freshness schema. Ask for the 001-format return: {ack, glyph_read,
hostile_note, next} — glyph_read must cover seq and epoch read cold from
the header.
