"""QuickXorHash (OneDrive/Graph) — pure Python, streaming.

160-bit circular XOR: byte i is XORed at bit offset (i*11) mod 160 (wrapping);
finally the 64-bit little-endian length is XORed into the last 64 bits.
Output: base64 of the 20-byte buffer (Graph's file.hashes.quickXorHash).
"""

from __future__ import annotations

import base64

_MASK = (1 << 160) - 1


class QuickXorHash:
    def __init__(self):
        self._acc = 0
        self._length = 0

    def update(self, data: bytes):
        acc = self._acc
        offset = self._length
        for i, b in enumerate(data):
            v = b << (((offset + i) * 11) % 160)
            acc ^= (v & _MASK) | (v >> 160)
            acc &= _MASK
        self._acc = acc
        self._length += len(data)

    def digest_b64(self) -> str:
        acc = self._acc ^ (self._length << 96)
        return base64.b64encode(acc.to_bytes(20, "little")).decode("ascii")


def quickxorhash_file(path: str, chunk: int = 1 << 20) -> str:
    h = QuickXorHash()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.digest_b64()
