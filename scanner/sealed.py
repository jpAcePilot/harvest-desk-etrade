"""Hand the Positions results back to Claude, locked so only Claude can read them.

Claude sends a one-time public key with each request. The job locks the results with it (X25519 + Fernet)
and attaches them to its own run as notices, which Claude reads and unlocks with the matching private key.
Anyone else who sees the run sees only scrambled text.

  python -m scanner.sealed          (in the job: reads REPLY_KEY, prints ::notice lines)
"""
from __future__ import annotations

import base64
import gzip
import json
import os
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ROOT = Path(__file__).resolve().parent.parent
FILES = ("positions_out.json", "etrade_out.json")
CHUNK = 3000
INFO = b"harvest-desk-positions-reply"
RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


def _fernet(shared: bytes) -> Fernet:
    k = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=INFO).derive(shared)
    return Fernet(base64.urlsafe_b64encode(k))


def new_key() -> tuple[str, str]:
    """(private, public) as base64 strings."""
    p = X25519PrivateKey.generate()
    priv = p.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    return base64.b64encode(priv).decode(), base64.b64encode(p.public_key().public_bytes(**RAW)).decode()


def seal(pub_b64: str, data: bytes) -> str:
    eph = X25519PrivateKey.generate()
    shared = eph.exchange(X25519PublicKey.from_public_bytes(base64.b64decode(pub_b64)))
    return base64.b64encode(eph.public_key().public_bytes(**RAW)).decode() + "." + \
        _fernet(shared).encrypt(gzip.compress(data)).decode()


def unseal(priv_b64: str, box: str) -> bytes:
    eph, tok = box.split(".", 1)
    p = X25519PrivateKey.from_private_bytes(base64.b64decode(priv_b64))
    return gzip.decompress(_fernet(p.exchange(X25519PublicKey.from_public_bytes(base64.b64decode(eph)))).decrypt(tok.encode()))


def main() -> None:
    pub = os.environ.get("REPLY_KEY", "").strip()
    if not pub:
        print("no reply key: nothing to hand back")
        return
    files = {}
    for n in FILES:
        try:
            files[n] = json.loads((ROOT / n).read_text())
        except (OSError, ValueError):
            pass
    box = seal(pub, json.dumps(files).encode())
    parts = [box[i:i + CHUNK] for i in range(0, len(box), CHUNK)]
    for i, part in enumerate(parts):
        print(f"::notice title=hd {i:02d}/{len(parts):02d}::{part}")


if __name__ == "__main__":
    main()
