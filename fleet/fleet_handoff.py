#!/usr/bin/env python3
"""fleet_handoff — ASNB + glyph-state fleet handoff envelopes (built 2026-11-28).

Dennis's correction (2026-11-26): fleet communication "shouldn't be all txt" —
glyphs, binary, and metadata are the intended transfer layer. This module is
that layer for agent-to-agent handoffs:

  payload (sender / recipient / subject / body)
    + glyph-state header (ASIN-HHC-GLYPH-STATE schema v1.1.0, ANU-28 glyphs)
    -> ASNB v2 envelope (asinbin2.py): SHA-256 trailer + Ed25519 signature
    -> receiver verifies hash + signature, validates the glyph-state header,
       reassembles the body, and fails closed on ANY mismatch.

The wire records reuse ASNB's fixed 6-field schema (id, type, name, status,
anchor, created) — no format change, so any fleet agent with asinbin2.py can
open the envelope:

  1. type=fleet-handoff    name=subject          anchor="glyph:"+checksum[:16]
  2. type=handoff-parties  name=sender           status="to:"+recipient
                           anchor=signer pubkey fingerprint (16 hex)
  3. type=glyph-state      name=canonical JSON of the glyph-state header
  4.. type=handoff-body    name=body chunk (<=24000 UTF-8 bytes each),
                           status="chunk i/n", anchor=str(i)
  N. type=handoff-end      name=sha256(body) hex, anchor=str(n chunks)

Glyph-state header follows the runtime schema at
runlab/apps/harmony/harmony-assistant/runtime/glyph-state/schema/
glyph-state-schema.json: {protocol_id, runtime_version, state_vector{
timestamp, seed, glyphs[], checksum}} where each glyph atom carries
{id, symbol, frequency, phase, coordinates{x,y,z}, entropy} and the checksum
is sha256(json.dumps(glyphs, sort_keys=True)) — the V003 method in
deterministic-verification.json. Glyph symbols/frequencies come from the
ANU-28 lexicon (anu28_lexicon.json: prime_8 / elemental_12 / signal_8);
selection is deterministic from the payload, mirroring glyph_decoder.py's
normalize -> closest-prime-frequency match.

v2 freshness delta (2026-11-30, BINARY-HANDOFF.md): LIVE-EXCHANGE-001's
hostile note (GrokAce) — with no seq/epoch in the signed header, a captured
valid envelope could be replayed in the live path. The glyph-state header is
now runtime_version v1.2.0: state_vector carries `seq` (u64, strictly
monotonic per sender) and `epoch` (unix seconds, accepted within a ±300 s
window). The header record lies inside the ASNB v2 signed preimage (the
Ed25519 signature covers every preceding byte, header included), and the
v1.2.0 header checksum (V004) is computed over {epoch, glyphs, seq}, so the
freshness fields are bound at both layers. Receivers enforce freshness at
decode time with check_freshness(): stale epoch or a seq not greater than
the last accepted seq for that (sender, signer) is rejected, fail closed.
Pre-v2 headers (v1.1.0, e.g. LIVE-EXCHANGE-001) still decode for audit, but
carry no seq/epoch and are rejected whenever freshness is enforced.

Honesty lines (CP-0019): ASNB is an ENCODING, not encryption. The signature
proves origin and the hash proves integrity; nothing here hides content.
No coherence value is carried or implied — the ASIN HOS 0.78 figure is a
placeholder on HOLD and is never presented as measured.

Keys: never defaulted. Pass --seed-file / --pub-file explicitly, exactly as
asinbin2.py requires (asinbin2.genkey makes a 0700 dir / 0600 seed pair).

Usage:
  python3 fleet_handoff.py genkey <dir>
  python3 fleet_handoff.py send <payload.json> <out.asnb> --seed-file <dir/asnb2.seed>
      --seq-file <counter.json>        (or --seq <u64>; --epoch <unix> optional)
  python3 fleet_handoff.py receive <in.asnb> --pub-file <dir/asnb2.pub>
      [--freshness-file <state.json>] [--window 300] [--now <unix>]
"""
import sys, os, re, json, math, time, hashlib, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).parent))  # asinbin2 + ed25519
import asinbin2
from asinbin2 import AsnbError

DEFAULT_LEXICON = pathlib.Path(
    "/home/hatch/workspace/runlab/fisher/stage/"
    "1O2yhRn5Ne0MgZnFhZWbqzgAGvH3KIdEV/anu28_lexicon.json")
CHUNK_BYTES = 24000  # safely under ASNB's u16 field-length cap (65535 bytes)
GLYPH_ID_RE = re.compile(r"^[A-Z0-9]{4}$")
HEADER_VERSION = "v1.2.0"        # glyph-state header with seq + epoch (V004)
LEGACY_HEADER_VERSION = "v1.1.0"  # pre-freshness header (V003, audit decode only)
U64_MAX = 2 ** 64 - 1
DEFAULT_FRESHNESS_WINDOW = 300   # seconds; epoch accepted within ±window


# ---------------------------------------------------------------- glyph state
def _canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def glyph_checksum(glyphs):
    """V003: sha256 of the canonical glyph serialization (header v1.1.0)."""
    return hashlib.sha256(_canonical(glyphs).encode()).hexdigest()


def state_checksum(glyphs, seq, epoch):
    """V004: sha256 of the canonical {epoch, glyphs, seq} object — binds the
    freshness fields into the header checksum preimage (header v1.2.0)."""
    return hashlib.sha256(
        _canonical({"epoch": epoch, "glyphs": glyphs, "seq": seq}).encode()
    ).hexdigest()


def _check_seq_epoch(seq, epoch):
    if isinstance(seq, bool) or not isinstance(seq, int) \
            or not (0 <= seq <= U64_MAX):
        raise AsnbError(f"seq {seq!r} is not a u64")
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch <= 0:
        raise AsnbError(f"epoch {epoch!r} is not a positive unix-seconds int")


def build_glyph_state(sender, recipient, subject, body, created, lexicon_path=None,
                      seq=None, epoch=None):
    """Deterministic ANU-28 glyph-state header for a handoff (v1.2.0).

    Glyph 0: prime-8 glyph whose frequency is closest to the payload's
    normalized base frequency (glyph_decoder.py's method). Glyphs 1-2:
    signal-8 ring markers for the transfer itself (Upload from the sender,
    Execute on receipt). Phases/entropy derive from the payload hash, so the
    same payload always seals to the same state. seq (u64) and epoch (unix
    seconds) are required: they sit in state_vector, inside the signed
    preimage, and are bound by the V004 checksum.
    """
    if seq is None or epoch is None:
        raise AsnbError("glyph-state header v1.2.0 requires seq and epoch")
    _check_seq_epoch(seq, epoch)
    lex = json.loads(pathlib.Path(lexicon_path or DEFAULT_LEXICON).read_text())
    prime, signal = lex["prime_8"], lex["signal_8"]
    digest = hashlib.sha256(f"{sender}|{recipient}|{subject}|{body}".encode()).digest()

    base = sum(ord(c) for c in subject) % 1000 or 428
    sym0, data0 = min(prime.items(), key=lambda kv: abs(kv[1]["freq"] - base))
    chosen = [(sym0, float(data0["freq"]))]
    for s in ("△", "●"):  # Upload, Execute — the signal ring's transfer pair
        if s in signal:
            chosen.append((s, 0.0))  # signal ring carries names, not frequencies

    glyphs = []
    for i, (sym, freq) in enumerate(chosen):
        phase = round((digest[2 * i] / 255.0) * 360.0, 2)
        ang = math.radians(phase)
        glyphs.append({
            "id": f"GLY{i}",
            "symbol": sym,
            "frequency": freq,
            "phase": phase,
            "coordinates": {"x": round(50.0 * math.cos(ang), 4),
                            "y": round(50.0 * math.sin(ang), 4), "z": 0.0},
            "entropy": round(digest[8 + i] / 255.0, 6),
            "metadata": {"provenance": f"fleet-handoff-{sender}-to-{recipient}",
                         "ring": "prime_8" if i == 0 else "signal_8"},
        })
    seed = "FLEET-HANDOFF-" + hashlib.sha256(
        f"{sender}|{created}".encode()).hexdigest()[:16].upper()
    return {"protocol_id": "ASIN-HHC-GLYPH-STATE", "runtime_version": HEADER_VERSION,
            "state_vector": {"timestamp": created, "seed": seed, "seq": seq,
                             "epoch": epoch, "glyphs": glyphs,
                             "checksum": state_checksum(glyphs, seq, epoch)}}


def validate_glyph_state(header):
    """Schema-lite validation against glyph-state-schema.json plus the
    header checksum recompute (V003 for legacy v1.1.0, V004 for v1.2.0).
    Raises AsnbError on any failure (fail closed)."""
    if not isinstance(header, dict):
        raise AsnbError("glyph-state header is not an object")
    for k in ("protocol_id", "runtime_version", "state_vector"):
        if k not in header:
            raise AsnbError(f"glyph-state header missing {k!r}")
    if header["protocol_id"] != "ASIN-HHC-GLYPH-STATE":
        raise AsnbError(f"unexpected protocol_id {header['protocol_id']!r}")
    sv = header["state_vector"]
    for k in ("timestamp", "seed", "glyphs", "checksum"):
        if k not in sv:
            raise AsnbError(f"glyph-state state_vector missing {k!r}")
    for g in sv["glyphs"]:
        for k in ("id", "symbol", "frequency", "phase", "coordinates", "entropy"):
            if k not in g:
                raise AsnbError(f"glyph atom missing {k!r}")
        if not GLYPH_ID_RE.match(str(g["id"])):
            raise AsnbError(f"glyph atom id {g['id']!r} fails schema pattern")
        if not (0 <= float(g["phase"]) <= 360):
            raise AsnbError("glyph atom phase out of range 0..360")
        for axis in ("x", "y", "z"):
            if axis not in g["coordinates"]:
                raise AsnbError(f"glyph atom coordinates missing {axis!r}")
    version = header["runtime_version"]
    if version == LEGACY_HEADER_VERSION:
        if glyph_checksum(sv["glyphs"]) != sv["checksum"]:
            raise AsnbError("glyph-state checksum fail — header tampered or corrupt")
        return True
    if version != HEADER_VERSION:
        raise AsnbError(f"unsupported glyph-state runtime_version {version!r}")
    for k in ("seq", "epoch"):
        if k not in sv:
            raise AsnbError(f"glyph-state v1.2.0 state_vector missing {k!r}")
    _check_seq_epoch(sv["seq"], sv["epoch"])
    if state_checksum(sv["glyphs"], sv["seq"], sv["epoch"]) != sv["checksum"]:
        raise AsnbError("glyph-state checksum fail — header (incl. seq/epoch) "
                        "tampered or corrupt")
    return True


# ------------------------------------------------------------------- envelope
def build_handoff(payload, seed_hex, lexicon_path=None, seq=None, epoch=None):
    """payload: {sender, recipient, subject, body, created?, seq?, epoch?}.
    Returns the signed ASNB v2 envelope bytes. v2 envelopes REQUIRE a seq
    (u64, monotonic per sender — argument, payload field, or the CLI's
    --seq/--seq-file); epoch defaults to the current unix time. The seq and
    epoch land in the glyph-state header (v1.2.0), inside the signed
    preimage. A caller-supplied glyph_state header is carried as-is only if
    it is a v1.2.0 header carrying this envelope's seq/epoch; otherwise one
    is built deterministically."""
    for k in ("sender", "recipient", "subject", "body"):
        if k not in payload:
            raise AsnbError(f"payload missing {k!r}")
    created = payload.get("created") or _now()
    if seq is None:
        seq = payload.get("seq")
    if epoch is None:
        epoch = payload.get("epoch")
    if seq is None:
        raise AsnbError("v2 fleet envelope requires a seq (u64, monotonic per "
                        "sender) — pass seq, payload['seq'], or --seq/--seq-file")
    if epoch is None:
        epoch = int(time.time())
    _check_seq_epoch(seq, epoch)
    header = payload.get("glyph_state")
    if header is not None:
        validate_glyph_state(header)
        hsv = header["state_vector"]
        if header["runtime_version"] != HEADER_VERSION \
                or hsv.get("seq") != seq or hsv.get("epoch") != epoch:
            raise AsnbError("caller-supplied glyph_state is not a v1.2.0 header "
                            "carrying this envelope's seq/epoch")
    else:
        header = build_glyph_state(
            payload["sender"], payload["recipient"], payload["subject"],
            payload["body"], created, lexicon_path, seq=seq, epoch=epoch)
    checksum = header["state_vector"]["checksum"]

    import ed25519
    pub_hex = ed25519.pubkey_from_seed(bytes.fromhex(seed_hex)).hex()
    hid = "HO-" + hashlib.sha256(
        f"{payload['sender']}|{payload['recipient']}|{payload['subject']}|{created}|{seq}"
        .encode()).hexdigest()[:12]

    body = payload["body"]
    chunks, buf = [], ""
    for ch in body:
        if len((buf + ch).encode()) > CHUNK_BYTES:
            chunks.append(buf); buf = ch
        else:
            buf += ch
    chunks.append(buf)

    rows = [
        {"id": hid, "type": "fleet-handoff", "name": payload["subject"],
         "status": "sealed", "anchor": "glyph:" + checksum[:16], "created": created},
        {"id": hid, "type": "handoff-parties", "name": payload["sender"],
         "status": "to:" + payload["recipient"], "anchor": pub_hex[:16],
         "created": created},
        {"id": hid, "type": "glyph-state", "name": _canonical(header),
         "status": "header", "anchor": checksum[:16], "created": created},
    ]
    for i, c in enumerate(chunks):
        rows.append({"id": hid, "type": "handoff-body", "name": c,
                     "status": f"chunk {i + 1}/{len(chunks)}", "anchor": str(i),
                     "created": created})
    rows.append({"id": hid, "type": "handoff-end",
                 "name": hashlib.sha256(body.encode()).hexdigest(),
                 "status": "eof", "anchor": str(len(chunks)), "created": created})
    return asinbin2.encode(rows, seed_hex)


def open_handoff(data, pubkey_hex):
    """Verify + decode an envelope. asinbin2.decode checks the SHA-256
    trailer and the Ed25519 signature first and fails closed; this layer
    then checks record structure, glyph-state validity, chunk continuity,
    and the body hash. Returns the structured payload dict."""
    rows = asinbin2.decode(data, pubkey_hex)
    if len(rows) < 5:
        raise AsnbError("envelope too short — not a fleet handoff")
    meta, parties, grow = rows[0], rows[1], rows[2]
    if meta["type"] != "fleet-handoff" or parties["type"] != "handoff-parties" \
            or grow["type"] != "glyph-state":
        raise AsnbError("record layout mismatch — not a fleet handoff envelope")
    if not parties["status"].startswith("to:"):
        raise AsnbError("parties record malformed")
    header = json.loads(grow["name"])
    validate_glyph_state(header)
    if meta["anchor"] != "glyph:" + header["state_vector"]["checksum"][:16]:
        raise AsnbError("meta anchor does not match glyph-state checksum")

    end = rows[-1]
    if end["type"] != "handoff-end":
        raise AsnbError("missing handoff-end record")
    n = int(end["anchor"])
    chunks = rows[3:-1]
    if len(chunks) != n:
        raise AsnbError(f"chunk count mismatch: end record says {n}, found {len(chunks)}")
    for i, c in enumerate(chunks):
        if c["type"] != "handoff-body" or c["anchor"] != str(i) \
                or c["status"] != f"chunk {i + 1}/{n}":
            raise AsnbError(f"body chunk {i} out of order or malformed")
    body = "".join(c["name"] for c in chunks)
    if hashlib.sha256(body.encode()).hexdigest() != end["name"]:
        raise AsnbError("body hash fail — reassembled body does not match end record")

    sv = header["state_vector"]
    return {"sender": parties["name"], "recipient": parties["status"][3:],
            "subject": meta["name"], "body": body, "created": meta["created"],
            "handoff_id": meta["id"], "glyph_state": header,
            "signer_fpr": parties["anchor"],
            "header_version": header["runtime_version"],
            "seq": sv.get("seq"), "epoch": sv.get("epoch")}


# ----------------------------------------------------------------- freshness
def check_freshness(decoded, state, now=None, window=DEFAULT_FRESHNESS_WINDOW):
    """Receiver-side freshness policy, enforced at decode time (v2 delta).

    `decoded` is open_handoff()'s return dict; `state` maps
    "sender@signer-fingerprint" -> {"seq": int, "epoch": int} for the last
    accepted envelope and is mutated on success (the caller persists it).
    Rejects, fail closed: a pre-v2 envelope (no seq/epoch), an epoch outside
    ±window seconds of the receiver's clock, or a seq not strictly greater
    than the last accepted seq from that sender+signer (a replay)."""
    seq, epoch = decoded.get("seq"), decoded.get("epoch")
    if seq is None or epoch is None:
        raise AsnbError("freshness: envelope carries no seq/epoch (pre-v2 "
                        "header) — rejected under freshness policy")
    now = int(time.time()) if now is None else int(now)
    if abs(now - int(epoch)) > window:
        raise AsnbError(f"freshness: epoch {epoch} is outside the ±{window}s "
                        f"window around receiver time {now} — stale or "
                        "future-dated envelope")
    key = f"{decoded['sender']}@{decoded.get('signer_fpr', '?')}"
    last = state.get(key)
    if last is not None and seq <= int(last["seq"]):
        raise AsnbError(f"freshness: seq {seq} from {key} is not greater than "
                        f"last accepted seq {last['seq']} — replay rejected")
    state[key] = {"seq": seq, "epoch": epoch}
    return True


def next_seq(counter_file):
    """Sender-side monotonic seq source: reads {"last_seq": n} from
    counter_file, persists n+1, returns n+1. First use returns 1. Keep the
    counter next to the sender's keypair — seq is scoped per signer."""
    p = pathlib.Path(counter_file)
    last = 0
    if p.exists():
        last = int(json.loads(p.read_text())["last_seq"])
    nxt = last + 1
    if nxt > U64_MAX:
        raise AsnbError("seq counter exhausted the u64 space")
    p.write_text(json.dumps({"last_seq": nxt}))
    return nxt


def _now():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _opt(flag):
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else None


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "genkey":
        asinbin2.genkey(sys.argv[2])
    elif cmd == "send":
        seed_f = _opt("--seed-file")
        if not seed_f:
            sys.exit("send requires --seed-file <path> (no default key)")
        payload = json.loads(pathlib.Path(sys.argv[2]).read_text())
        seq = None
        if _opt("--seq-file"):
            seq = next_seq(_opt("--seq-file"))
        elif _opt("--seq") is not None:
            seq = int(_opt("--seq"))
        epoch = int(_opt("--epoch")) if _opt("--epoch") is not None else None
        try:
            blob = build_handoff(payload, pathlib.Path(seed_f).read_text().strip(),
                                 _opt("--lexicon"), seq=seq, epoch=epoch)
        except AsnbError as e:
            sys.exit(f"SEAL FAILED: {e}")
        pathlib.Path(sys.argv[3]).write_bytes(blob)
        print(f"sealed {len(blob)} bytes -> {sys.argv[3]} "
              f"(sha256 {hashlib.sha256(blob).hexdigest()})")
    elif cmd == "receive":
        pub_f = _opt("--pub-file")
        if not pub_f:
            sys.exit("receive requires --pub-file <path> (v2 fails closed without it)")
        try:
            out = open_handoff(pathlib.Path(sys.argv[2]).read_bytes(),
                               pathlib.Path(pub_f).read_text().strip())
            ff = _opt("--freshness-file")
            if ff:
                fp = pathlib.Path(ff)
                state = json.loads(fp.read_text()) if fp.exists() else {}
                now = int(_opt("--now")) if _opt("--now") is not None else None
                window = int(_opt("--window")) \
                    if _opt("--window") is not None else DEFAULT_FRESHNESS_WINDOW
                check_freshness(out, state, now=now, window=window)
                fp.write_text(json.dumps(state, indent=1))
                print(f"FRESHNESS_OK seq={out['seq']} epoch={out['epoch']} "
                      f"window=±{window}s")
        except AsnbError as e:
            print(f"REJECTED: {e}"); sys.exit(1)
        print(json.dumps(out, indent=1, ensure_ascii=False))
    else:
        sys.exit("usage: fleet_handoff.py genkey|send|receive ...")
