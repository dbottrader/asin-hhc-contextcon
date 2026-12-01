"""Receiver — ContextCon milestone 4 core: handoff over Meko.

The receiver's loop, exactly as the demo runs it:

1. `context_search` the datapack for the subject — shared memory answers
   "what do we know about this?" with relevance scores.
2. Pull the sealed envelope bytes with `artifact_get` (base64 body).
3. Verify LOCALLY with the existing fleet verifier (`open_handoff`):
   SHA-256 trailer, Ed25519 signature, glyph-state, body hash. Meko is
   transport and memory; the seal is the source of truth.
4. Enforce the freshness policy (seq/epoch, durable per-signer state).
5. Log the verdict — ACCEPT or REFUSE, with the reason — back to the
   datapack as a decision trace. A refusal teaches everyone.

Offline-testable: pass any object with the bridge's method surface.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fleet"))
sys.path.insert(0, os.path.expanduser("~/workspace/asinmcp"))

import fleet_handoff  # noqa: E402  (the existing, unchanged verifier)


class ReceiverState:
    """Durable per-signer last-seq state (GrokAce's standing requirement:
    state loss reopens in-window replay, so this persists to disk)."""

    def __init__(self, path: str):
        self.path = path
        self.state: dict = {}
        if os.path.exists(path):
            self.state = json.load(open(path))

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.state, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)


def receive(bridge, datapack_id: str, artifact_name: str, pubkey_hex: str,
            state: ReceiverState, conversation_id: str | None = None,
            now: int | None = None) -> dict:
    """Fetch + verify one envelope. Returns the verdict dict either way;
    raises only for transport failures, never for a bad envelope — a bad
    envelope is a REFUSAL verdict, which is data, not an exception."""
    try:
        raw_b64 = bridge.artifact_get(datapack_id, artifact_name)
    except Exception:
        # Cold receiver (a different process than the sender): the name ->
        # hash map is empty, so resolve the hash from the sender's pointer
        # memory, which is what the pointer memory exists for.
        hits = bridge.memory_search(datapack_id, artifact_name)
        rows = hits.get("results", hits) if isinstance(hits, dict) else hits
        digest = None
        for m in (rows or []):
            fm = re.search(r"sha256=([0-9a-f]{64})", m.get("memory", ""))
            if fm and artifact_name in m.get("memory", ""):
                digest = fm.group(1)
                break
        if not digest:
            raise
        raw_b64 = bridge.artifact_get(datapack_id, digest)
    body = raw_b64.get("content_b64") or raw_b64.get("content") or ""
    data = base64.b64decode(body)
    digest = hashlib.sha256(data).hexdigest()

    verdict = {"artifact": artifact_name, "sha256": digest, "bytes": len(data)}
    try:
        decoded = fleet_handoff.open_handoff(data, pubkey_hex)
        fleet_handoff.check_freshness(decoded, state.state, now=now)
        state.save()
        verdict.update({"verdict": "ACCEPTED", "subject": decoded["subject"],
                        "sender": decoded["sender"], "seq": decoded.get("seq"),
                        "handoff_id": decoded.get("handoff_id")})
    except Exception as e:  # seal, structure, or freshness failure -> refuse
        verdict.update({"verdict": "REFUSED", "reason": str(e)})

    if conversation_id:
        bridge.log_trace(datapack_id, conversation_id, verdict)
    # Decision traces must be auditable: conversation read-back on the live
    # server does not surface them (verified 2026-12-01), so the verdict is
    # also written as a searchable memory. An auditor finds traces by
    # searching memory, which is proven retrievable cross-agent.
    try:
        bridge.memory_add(
            datapack_id,
            "Decision trace: " + json.dumps(verdict, sort_keys=True))
    except Exception:
        pass  # trace memory is additive; the verdict itself already returned
    return verdict


def search_context(bridge, datapack_id: str, query: str) -> dict | list:
    """Step 1 of the loop, exposed for the demo script."""
    return bridge.context_search(datapack_id, query)
