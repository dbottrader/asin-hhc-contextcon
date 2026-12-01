"""Datapack loader — ContextCon milestone 3.

Loads our verified record into the shared Meko datapack:

- Pocket Pal fact cards  -> one memory_add per card (fact text + card id +
  sha256 of the card's canonical bytes, so a retrieved card can be checked
  against the record it came from).
- Sealed ASNB envelopes  -> artifact_put, byte-intact (a seal only verifies
  against the exact bytes). Stored base64 in the artifact body with the
  sha256 alongside in a memory entry.
- Record documents       -> listed for the knowledge base; KB upload uses
  Meko's document tool, wired in load_kb() (kept separate because document
  indexing is async on Meko's side).

Usage:
    python3 loader.py --dry-run            # print the full plan, touch nothing
    MEKO_API_KEY=... python3 loader.py --datapack asin-hhc-shared

Dry-run is the default when MEKO_API_KEY is not set: the loader prints
exactly what it would send and exits 0. Nothing here invents data — every
item comes from the files named in SOURCES below.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from meko_bridge.client import MekoBridge, MekoNotConfigured  # noqa: E402

HOME = os.path.expanduser("~")
_REPO = os.path.dirname(os.path.abspath(__file__))
FACTS_JSON = os.path.join(_REPO, "data/facts.json") if os.path.exists(os.path.join(_REPO, "data/facts.json")) else os.path.join(HOME, "workspace/pocket-pal/facts.json")
HANDOFF_DIR = os.path.join(_REPO, "data/envelopes") if os.path.isdir(os.path.join(_REPO, "data/envelopes")) else os.path.join(HOME, "workspace/asinmcp/handoff-demo")
_DOCS_LOCAL = [os.path.join(_REPO, "data/docs", n) for n in
               ("BINARY-HANDOFF.md", "LIVE-EXCHANGE-002.md", "LIVE-EXCHANGE-001.md")]
KB_DOCS = _DOCS_LOCAL if all(os.path.exists(d) for d in _DOCS_LOCAL) else [
    os.path.join(HOME, "workspace/asinmcp/BINARY-HANDOFF.md"),
    os.path.join(HOME, "workspace/asinmcp/handoff-demo/LIVE-EXCHANGE-002.md"),
    os.path.join(HOME, "workspace/asinmcp/handoff-demo/LIVE-EXCHANGE-001.md"),
]


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def card_memory_payload(card: dict) -> str:
    """The memory text for one fact card: fact + provenance footer."""
    canonical = json.dumps(card, sort_keys=True).encode("utf-8")
    return (
        f"{card['fact']}\n"
        f"[fact-card id={card['id']} sha256={sha256_hex(canonical)} "
        f"source=pocket-pal/facts.json]"
    )


def build_plan() -> dict:
    facts = json.load(open(FACTS_JSON))
    plan = {"memories": [], "artifacts": [], "artifact_memories": [], "kb_docs": []}
    for card in facts["cards"]:
        plan["memories"].append({"card_id": card["id"], "content": card_memory_payload(card)})
    for name in sorted(os.listdir(HANDOFF_DIR)):
        if name.endswith(".asnb"):
            raw = open(os.path.join(HANDOFF_DIR, name), "rb").read()
            plan["artifacts"].append({
                "name": name,
                "sha256": sha256_hex(raw),
                "bytes": len(raw),
                "content_b64": base64.b64encode(raw).decode("ascii"),
            })
            plan["artifact_memories"].append({
                "content": (
                    f"Sealed ASNB envelope artifact '{name}' "
                    f"(sha256={sha256_hex(raw)}, {len(raw)} bytes) is stored in this "
                    f"datapack. Retrieve the artifact bytes and verify the Ed25519 "
                    f"seal locally before acting on its contents."
                )
            })
    for path in KB_DOCS:
        if os.path.exists(path):
            plan["kb_docs"].append({"path": path, "sha256": sha256_hex(open(path, 'rb').read())})
    return plan


def run(datapack: str, dry_run: bool) -> int:
    plan = build_plan()
    print(f"plan: {len(plan['memories'])} fact-card memories, "
          f"{len(plan['artifacts'])} envelope artifacts, "
          f"{len(plan['kb_docs'])} knowledge docs")
    if dry_run:
        for m in plan["memories"]:
            print(f"  memory_add [{m['card_id']}] {m['content'][:90]}...")
        for a in plan["artifacts"]:
            print(f"  artifact_put [{a['name']}] {a['bytes']} bytes sha256={a['sha256'][:16]}...")
        for d in plan["kb_docs"]:
            print(f"  kb_upload {os.path.basename(d['path'])} sha256={d['sha256'][:16]}...")
        print("dry run — nothing sent")
        return 0
    bridge = MekoBridge()
    if len(datapack) != 36 or datapack.count("-") != 4:
        # a name was given; the live API wants the datapack UUID
        for d in bridge.list_datapacks():
            if d.get("datapack_name") == datapack:
                datapack = d["datapack_id"]
                break
        else:
            print(f"datapack '{datapack}' not found")
            return 2
    print(f"loading into datapack {datapack}")
    for m in plan["memories"]:
        bridge.memory_add(datapack, m["content"])
    for a, am in zip(plan["artifacts"], plan["artifact_memories"]):
        bridge.artifact_put(datapack, a["name"], a["content_b64"])
        bridge.memory_add(datapack, am["content"])
    print("loaded. KB document upload is a separate step (indexing is async).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--datapack", default="asin-hhc-shared")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    live_ok = os.environ.get("MEKO_API_KEY") or os.environ.get("MEKO_VIA_CONNECTOR") == "1"
    dry = args.dry_run or not live_ok
    try:
        return run(args.datapack, dry)
    except MekoNotConfigured as e:
        print(f"bridge unplugged: {e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
