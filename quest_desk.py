"""QUEST verification desk — claims in, verdicts out, all over Meko.

The flow our quests already run, with the datapack as the desk:

1. A claimant publishes a claim: a findable memory stating the claim, plus
   the evidence sealed as an ASNB envelope artifact (fleet handoff v2).
2. A verifier seat — a different agent identity — pulls the claim cold,
   verifies the evidence seal locally, then checks the claim's assertions
   against the verified fact cards in shared memory.
3. The verdict (ACCEPT or REFUSE, with the reason) is logged as a decision
   trace. A refusal teaches everyone; that is the demo's core story.

The desk is scoped to escrow-shaped claims, which is what our quests
produce: how many escrows, funded at how much, claimed or not.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fleet"))
sys.path.insert(0, os.path.expanduser("~/workspace/asinmcp"))

from meko_bridge.client import MekoBridge  # noqa: E402
import fleet_handoff  # noqa: E402
import receiver as rx  # noqa: E402
import sender as tx  # noqa: E402

DP = "490b56bf-b3f0-4c3a-b80c-5453ead2457d"
CLAIMANT_SEED = bytes(range(32))  # ephemeral claimant keypair for the desk demo
CLAIMANT_PUB = fleet_handoff.Ed25519PublicKey.from_seed(CLAIMANT_SEED).hex() \
    if hasattr(fleet_handoff, "Ed25519PublicKey") else None


def claimant_pub() -> str:
    # demo.py derives the pubkey the same way the fleet code does
    import ed25519 as _e  # asinmcp's bundled module, on sys.path
    return _e.pubkey_from_seed(CLAIMANT_SEED).hex()


def publish_claim(bridge, dp: str, claim: str, subject: str, seq_file: str) -> dict:
    sent = tx.send(bridge, dp,
                   {"sender": "claimant", "recipient": "verifier",
                    "subject": subject, "body": claim},
                   CLAIMANT_SEED.hex(), seq_file)
    bridge.memory_add(
        dp, f"Quest claim awaiting verification: '{claim}' — evidence artifact "
            f"'{sent['artifact']}', sha256={sent['sha256']}, claimant pubkey "
            f"{claimant_pub()}. A verifier seat checks the seal and the record "
            f"before this claim is believed.")
    return sent


def check_assertions(claim: str, card_text: str) -> tuple[bool, str]:
    """Escrow-shaped assertion check: funded count/price and claim polarity."""
    num = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    cm = re.search(r"(\d+|one|two|three|four|five) escrows? funded at ([0-9.]+)", claim)
    if cm:
        n = int(cm.group(1)) if cm.group(1).isdigit() else num[cm.group(1)]
        price = cm.group(2)
        pattern = rf"({n}|{'|'.join(k for k, v in num.items() if v == n)}) escrows? were funded at {re.escape(price)}"
        if not re.search(pattern, card_text):
            return False, f"record does not back '{cm.group(0)}'"
    claim_says_claimed = bool(re.search(r"escrows? (were|was) claimed|paid out", claim))
    card_says_none = "no claims" in card_text or "received no claims" in card_text
    if claim_says_claimed and card_says_none:
        return False, "record says the escrows received no claims; the claim says otherwise"
    return True, "assertions match the verified record"


def verify_claim(verifier_bridge, dp: str, artifact_name: str, state: rx.ReceiverState) -> dict:
    verdict = rx.receive(verifier_bridge, dp, artifact_name, claimant_pub(), state,
                         conversation_id=verifier_bridge.ensure_conversation(dp))
    if verdict["verdict"] != "ACCEPTED":
        return verdict  # seal or freshness refusal stands on its own
    # seal is good; now the record check, against the fact cards in memory
    hits = verifier_bridge.context_search(dp, verdict["subject"])
    buckets = hits.get("results", hits) if isinstance(hits, dict) else {}
    card_text = ""
    for m in buckets.get("memory", []):
        if "[fact-card id=" in m.get("memory", ""):
            card_text = m["memory"]
            break
    body = verdict.get("subject", "")
    claim_text = ""
    raw = verifier_bridge.artifact_get(dp, verdict["sha256"])
    import base64 as _b64
    data = _b64.b64decode(raw.get("content_b64") or raw.get("content_base64") or "")
    claim_text = fleet_handoff.open_handoff(data, claimant_pub())["body"]
    ok, why = check_assertions(claim_text, card_text)
    verdict["record_check"] = why
    if not ok:
        verdict["verdict"] = "REFUSED"
        verdict["reason"] = why
        try:
            verifier_bridge.memory_add(dp, "Decision trace: " + json.dumps(verdict, sort_keys=True))
        except Exception:
            pass
    return verdict


def main() -> int:
    claimant = MekoBridge(agent_id="claimant")
    verifier = MekoBridge(agent_id="verifier")
    with tempfile.TemporaryDirectory() as tmp:
        seq_file = os.path.join(tmp, "claimant.seq.json")
        state = rx.ReceiverState(os.path.join(tmp, "verifier-state.json"))
        claims = [
            "Quest 001 is closed. Its two escrows funded at 5.0 HHC each and received no claims.",
            "Quest 001 is closed. Its two escrows funded at 5.0 HHC each and the escrows were claimed and paid out.",
        ]
        for claim in claims:
            sent = publish_claim(claimant, DP, claim, "Quest 001", seq_file)
            v = verify_claim(verifier, DP, sent["artifact"], state)
            print(f"claim: {claim[:80]}…")
            print(f"  verdict: {v['verdict']} — {v.get('record_check', v.get('reason', ''))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
