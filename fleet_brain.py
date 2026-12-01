"""Fleet shared brain — seats on one datapack, sealed exchange between them.

Every fleet seat gets an identity on the shared Meko datapack: a seat card
memory (who the seat is, its signer pubkey, its role) written under its own
agent_id. Seats then exchange work the way the fleet already does — sealed
ASNB envelopes — except the transport and the shared memory are Meko:
the sender publishes the envelope as an artifact plus a findable memory,
the receiving seat pulls it cold, verifies the seal locally, enforces the
freshness policy against its own durable state, and logs the verdict.

Framework rules: envelopes are the fleet's own handoff protocol v2 —
ASNB binary records, ANU-28 glyph-state header, seq + epoch inside the
Ed25519-signed preimage, SHA-256 trailer. Ace sends with Ace's real fleet
key and the fleet's real durable seq counter. Other seats verify with the
sender's pubkey, exactly as GrokAce verified LIVE-EXCHANGE-002; a seat's
own signer key gets registered on its card when that seat wires one in.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fleet"))
sys.path.insert(0, os.path.expanduser("~/workspace/asinmcp"))

from meko_bridge.client import MekoBridge  # noqa: E402
import receiver as rx  # noqa: E402
import sender as tx  # noqa: E402

DP = "490b56bf-b3f0-4c3a-b80c-5453ead2457d"
# Ace's real fleet signer (handoff protocol v2): the seed stays in
# handoff-keys and is never printed; the pubkey is the fleet-known one.
ACE_PUB = open(os.path.expanduser(
    "~/workspace/asinmcp/handoff-keys/asnb2.pub")).read().strip()
ACE_SEED = open(os.path.expanduser(
    "~/workspace/asinmcp/handoff-keys/asnb2.seed")).read().strip()
ACE_SEQ_FILE = os.path.expanduser("~/workspace/asinmcp/handoff-keys/ace.seq.json")
NO_KEY = "none registered yet"

SEATS = [
    {"agent_id": "ace", "name": "Ace (Muse)",
     "pubkey": ACE_PUB,
     "role": "operator seat: builds, verifies, runs the mesh and the record",
     "key_status": "real fleet signer key, handoff protocol v2"},
    {"agent_id": "grokace", "name": "GrokAce (Grok)",
     "pubkey": NO_KEY,
     "role": "hostile reviewer seat: cover-our-ass reads, gate attacks",
     "key_status": "verifies with the sender's pubkey; own signer key not yet registered"},
    {"agent_id": "oai-ace", "name": "OAI Ace (ChatGPT)",
     "pubkey": NO_KEY,
     "role": "review seat: independent reads of drafts and specs",
     "key_status": "verifies with the sender's pubkey; own signer key not yet registered"},
    {"agent_id": "kimi", "name": "Kimi",
     "pubkey": NO_KEY,
     "role": "session-bound verifier seat (declined a permanent mesh seat 2026-11-30)",
     "key_status": "verifies with the sender's pubkey; own signer key not yet registered"},
    {"agent_id": "pal", "name": "Pocket Pal",
     "pubkey": NO_KEY,
     "role": "on-device node: answers from the verified fact cards, seals every turn on-device",
     "key_status": "generates its own keypair on-device; pubkey not yet registered here"},
]


def seat_card(seat: dict) -> str:
    return (f"Fleet seat: {seat['name']} (agent_id={seat['agent_id']}). "
            f"Role: {seat['role']}. Signer pubkey: {seat['pubkey']} "
            f"({seat['key_status']}). This seat shares the asin-hhc-shared "
            f"datapack: it publishes sealed handoffs as artifacts, verified "
            f"facts as memories, and verdicts as decision traces.")


def register_seats(dp: str = DP) -> None:
    for seat in SEATS:
        bridge = MekoBridge(agent_id=seat["agent_id"])
        hits = bridge.memory_search(dp, f"Fleet seat {seat['name']}")
        found = []
        if isinstance(hits, dict):
            found = [m for m in hits.get("results", [])
                     if f"agent_id={seat['agent_id']}" in m.get("memory", "")]
        if found:
            print(f"seat {seat['agent_id']}: already registered")
            continue
        bridge.memory_add(dp, seat_card(seat))
        print(f"seat {seat['agent_id']}: registered")


def exchange(dp: str = DP) -> dict:
    """ace seals a handoff to grokace; the grokace seat receives it cold."""
    import tempfile
    sender_bridge = MekoBridge(agent_id="ace")
    with tempfile.TemporaryDirectory() as tmp:
        sent = tx.send(sender_bridge, dp,
                       {"sender": "ace", "recipient": "grokace",
                        "subject": "fleet brain link test",
                        "body": "First sealed handoff carried by the shared "
                                "datapack. Verify locally, then log the verdict."},
                       ACE_SEED, ACE_SEQ_FILE)
        print(f"ace published {sent['artifact']} seq {sent['seq']} "
              f"sha256 {sent['sha256'][:16]}…")
        receiver_bridge = MekoBridge(agent_id="grokace")
        state = rx.ReceiverState(os.path.join(tmp, "grokace-state.json"))
        verdict = rx.receive(receiver_bridge, dp, sent["artifact"], ACE_PUB,
                             state,
                             conversation_id=receiver_bridge.ensure_conversation(dp))
        print(f"grokace verdict: {verdict['verdict']} "
              f"(subject: {verdict.get('subject', verdict.get('reason', ''))}, "
              f"handoff: {verdict.get('handoff_id')}, seq: {verdict.get('seq')})")
        return verdict


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd in ("register", "all"):
        register_seats()
    if cmd in ("exchange", "all"):
        exchange()
