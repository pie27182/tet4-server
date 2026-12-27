"""The secure socket's cryptography: the key exchange and the stream cipher.

Key exchange: each side sends a 48-byte share, twelve little-endian dwords
TEA-encrypted under FIXED_KEY, whose plaintext is 24 random 16-bit values. Both
sides derive the same twelve-dword master key: the client's plaintext XOR the
server's. The key is fixed, so this hides nothing from anyone who sees both shares.

Stream: one cipher state per direction, an 8-byte block and an MT19937 generator seeded
with init_by_array. Each 8 bytes of plaintext are XORed with the block and with the next
two generator outputs, and are then the key (word0, word1, word0, word1) under which TEA
encrypts the block into the next one. docs/PROTOCOL.md section 5 has the details.
"""
import random
import secrets
import struct
from array import array
from typing import Sequence

MASK = 0xFFFFFFFF
MASK64 = 0xFFFFFFFFFFFFFFFF
DELTA = 0x9E3779B9
SUMS = tuple(DELTA * (i + 1) & MASK for i in range(32))   # TEA's running sum per round
FIXED_KEY = (0x21F72C9D, 0xCAE2A54B, 0xDE8F1DCA, 0x97D23A1C)
SHARE_SIZE = 48


# TEA, written for speed: the stream cipher runs it for every 8 bytes on the wire.
# Each round's sum is masked once; the bits above 32 never reach the low ones.

def tea_encrypt(v0: int, v1: int, key, mask: int = MASK, sums=SUMS) -> tuple[int, int]:
    """One block; or a block for each of many streams at once, with the mask and sums of
    `_lanes`: every number then holds a 32-bit value per stream, in 64-bit lanes. What the
    shifts and carries put above a value stays inside its lane until the mask drops it."""
    k0, k1, k2, k3 = key
    for s in sums:
        v0 = (v0 + (((v1 << 4) + k0) ^ ((v1 >> 5) + k1) ^ (s + v1))) & mask
        v1 = (v1 + (((v0 << 4) + k2) ^ ((v0 >> 5) + k3) ^ (s + v0))) & mask
    return v0, v1


def _lanes(streams: int) -> tuple[int, list[int]]:
    ones = int.from_bytes(b"\1\0\0\0\0\0\0\0" * streams, "little")
    return MASK * ones, [s * ones for s in SUMS]


def tea_decrypt(v0: int, v1: int, key) -> tuple[int, int]:
    k0, k1, k2, k3 = key
    for s in reversed(SUMS):
        v1 = (v1 - (((v0 << 4) + k2) ^ ((v0 >> 5) + k3) ^ (s + v0))) & MASK
        v0 = (v0 - (((v1 << 4) + k0) ^ ((v1 >> 5) + k1) ^ (s + v1))) & MASK
    return v0, v1


def _share_blocks(data: bytes, cipher) -> bytes:
    if len(data) != SHARE_SIZE:
        raise ValueError(f"a handshake share is {SHARE_SIZE} bytes, got {len(data)}")
    words = struct.unpack("<12I", data)
    out = []
    for i in range(0, 12, 2):
        out.extend(cipher(words[i], words[i + 1], FIXED_KEY))
    return struct.pack("<12I", *out)


def seal_share(plain: bytes) -> bytes:
    """Encrypt a plaintext share for the wire."""
    return _share_blocks(plain, tea_encrypt)


def open_share(wire: bytes) -> bytes:
    """Decrypt a share received from the wire."""
    return _share_blocks(wire, tea_decrypt)


def new_share() -> bytes:
    """A plaintext share made like GenerateKey's: 24 values of rand() % 0xFFFF."""
    return struct.pack("<24H", *(secrets.randbelow(0xFFFF) for _ in range(24)))


def master_key(client_wire: bytes, server_wire: bytes) -> tuple[int, ...]:
    client = struct.unpack("<12I", open_share(client_wire))
    server = struct.unpack("<12I", open_share(server_wire))
    return tuple(c ^ s for c, s in zip(client, server))


def mt19937(key) -> random.Random:
    """The client's MT19937, seeded with init_by_array. Python's own generator is the
    same MT19937 in C: given this state, getrandbits(32) yields the client's outputs."""
    mt = [19650218] + [0] * 623
    for i in range(1, 624):
        mt[i] = (1812433253 * (mt[i - 1] ^ (mt[i - 1] >> 30)) + i) & MASK
    i, j = 1, 0
    for _ in range(max(624, len(key))):
        mt[i] = ((mt[i] ^ (((mt[i - 1] ^ (mt[i - 1] >> 30)) * 1664525) & MASK))
                 + key[j] + j) & MASK
        i, j = i + 1, j + 1
        if i >= 624:
            mt[0], i = mt[623], 1
        if j >= len(key):
            j = 0
    for _ in range(623):
        mt[i] = ((mt[i] ^ (((mt[i - 1] ^ (mt[i - 1] >> 30)) * 1566083941) & MASK)) - i) & MASK
        i += 1
        if i >= 624:
            mt[0], i = mt[623], 1
    mt[0] = 0x80000000
    generator = random.Random()
    generator.setstate((3, (*mt, 624), None))
    return generator


class StreamCipher:
    """One direction of a secure connection; encrypt and decrypt share the state. A block
    is a 64-bit integer, its first byte the lowest."""

    def __init__(self, block_words, key_words):
        self._rng = mt19937(key_words)
        self._start(*block_words)

    def _start(self, word0: int, word1: int) -> None:
        self._block = word0 | word1 << 32
        self._pad = self._block ^ self._rng.getrandbits(64)     # what its bytes are XORed with
        self._head = b""                                        # its plaintext so far

    def encrypt(self, data: bytes) -> bytes:
        return encrypt_all([self], data)[0]

    def decrypt(self, data: bytes) -> bytes:
        plain = bytearray(self._head)
        done = len(plain)
        data = bytes(done) + data                               # from the start of the block
        for i in range(0, len(data), 8):
            sealed = data[i:i + 8]
            opened = (int.from_bytes(sealed, "little") ^ self._pad).to_bytes(8, "little")
            plain += opened[len(plain) - i:len(sealed)]
            if len(sealed) == 8:
                key = struct.unpack("<2I", plain[i:])
                self._start(*tea_encrypt(self._block & MASK, self._block >> 32, key + key))
        self._head = bytes(plain[len(data) & ~7:])
        return bytes(plain[done:])


def encrypt_all(ciphers: Sequence[StreamCipher], data: bytes) -> list[bytes]:
    """The same bytes encrypted for each of the streams. TEA, nearly all of the work, runs
    for all of them at once, which makes news for a room of six five times cheaper."""
    streams = len(ciphers)
    plains = [c._head + data for c in ciphers]          # each from the start of its block
    steps = max(map(len, plains)) // 8                  # the most blocks that one completes
    keys = array("Q", b"".join([p[:8 * steps].ljust(8 * steps, b"\0") for p in plains]))
    blocks = array("Q", b"".join([c._block.to_bytes(8, "little") for c in ciphers]))
    mask, sums = _lanes(streams)
    joined = int.from_bytes(blocks.tobytes(), "little")
    v0, v1 = joined & mask, joined >> 32 & mask
    for step in range(steps):
        joined = int.from_bytes(keys[step::steps].tobytes(), "little")
        k0, k1 = joined & mask, joined >> 32 & mask
        v0, v1 = tea_encrypt(v0, v1, (k0, k1, k0, k1), mask, sums)
        blocks.frombytes((v0 | v1 << 32).to_bytes(8 * streams, "little"))
    number, bits = int.from_bytes(data, "little"), (1 << 8 * len(data)) - 1
    sealed = []
    for i, (c, plain) in enumerate(zip(ciphers, plains)):
        own = int.from_bytes(blocks[i::streams].tobytes(), "little")
        done = len(plain) // 8
        pads = (own >> 64 ^ c._rng.getrandbits(64 * done)) << 64 | c._pad
        sealed.append(((number ^ pads >> 8 * len(c._head)) & bits).to_bytes(len(data), "little"))
        c._block, c._pad = own >> 64 * done & MASK64, pads >> 64 * done & MASK64
        c._head = plain[8 * done:]
    return sealed


def upstream_cipher(master) -> StreamCipher:
    """The cipher of the bytes the client sends."""
    return StreamCipher(master[6:8], master[8:12])


def downstream_cipher(master) -> StreamCipher:
    """The cipher of the bytes the server sends."""
    return StreamCipher(master[0:2], master[2:6])
