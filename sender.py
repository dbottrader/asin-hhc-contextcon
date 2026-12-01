"""Sender — ContextCon milestone 4 core: publish a sealed handoff via Meko.

Seals a fresh v2 envelope with the existing fleet code (seq from the
sender's durable counter, epoch = now, both inside the signed header),
stores the bytes as a datapack artifact, and adds the memory entry a
receiver's context_search will find. The seal is made from the exact
buffer that is stored — carrier bytes are never re-typed or re-encoded
by hand (the LIVE-EXCHANGE-002 lesson).
"""

from __future__ import annotations

import base64
import hashlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fleet"))
sys.path.insert(0, os.path.expanduser("~/workspace/asinmcp"))

import fleet_handoff  # noqa: E402


def send(bridge, datapack_id: str, payload: dict, seed_hex: str,
         seq_file: str) -> dict:
    seq = fleet_handoff.next_seq(seq_file)
    data = fleet_handoff.build_handoff(payload, seed_hex, seq=seq)
    digest = hashlib.sha256(data).hexdigest()
    name = f"handoff-{seq:04d}-{digest[:12]}.asnb"
    bridge.artifact_put(datapack_id, name, base64.b64encode(data).decode("ascii"))
    bridge.memory_add(
        datapack_id,
        f"Sealed handoff from {payload['sender']} to {payload['recipient']}: "
        f"'{payload['subject']}' — artifact '{name}', sha256={digest}, seq={seq}. "
        f"Retrieve the artifact and verify the seal locally before acting.",
    )
    return {"artifact": name, "sha256": digest, "seq": seq, "bytes": len(data)}
