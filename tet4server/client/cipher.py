"""The encryption of the client's sockets (HgSock3.dll, CHgSecureSocket).

First each side sends a share: 48 random bytes. Decrypted with TEA under a key that every
client has, and XORed with each other, the two give twelve numbers, from which each direction
has a stream of its own.

A stream goes by blocks of 8 bytes. A block is XORed with the state, 8 bytes too, and with 8
bytes of an MT19937; its plain bytes are then the TEA key (twice) that encrypts the state into
the next one. A block that a frame leaves unfinished goes on in the next frame.
"""
import random
import struct
from array import array

SHARE = 48
SHARE_KEY = 0x21F72C9D, 0xCAE2A54B, 0xDE8F1DCA, 0x97D23A1C
WORD, BLOCK = 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF
SUMS = [0x9E3779B9 * turn & WORD for turn in range(1, 33)]


def tea_encrypt(a, b, key, mask=WORD, sums=SUMS):
    """One block, two words; or with the mask and sums of `encrypt_all` a block of each of
    many streams at once: a number then has a word of every stream, 64 bits apart, so that
    what a shift or a sum puts above a word reaches no other before the mask drops it."""
    k0, k1, k2, k3 = key
    for sum in sums:
        a = (a + ((b << 4) + k0 ^ (b >> 5) + k1 ^ sum + b)) & mask
        b = (b + ((a << 4) + k2 ^ (a >> 5) + k3 ^ sum + a)) & mask
    return a, b


def tea_decrypt(a, b, key):
    k0, k1, k2, k3 = key
    for sum in reversed(SUMS):
        b = (b - ((a << 4) + k2 ^ (a >> 5) + k3 ^ sum + a)) & WORD
        a = (a - ((b << 4) + k0 ^ (b >> 5) + k1 ^ sum + b)) & WORD
    return a, b


def streams(client_share: bytes, server_share: bytes) -> tuple["Stream", "Stream"]:
    """What the client encrypts with, and what the server does."""
    client, server = (
        [word for a, b in struct.iter_unpack("<2I", share) for word in tea_decrypt(a, b, SHARE_KEY)]
        for share in (client_share, server_share))
    key = [a ^ b for a, b in zip(client, server)]
    return Stream(key[6:8], key[8:12]), Stream(key[0:2], key[2:6])


def mt19937(key: list[int]) -> random.Random:
    """Python's own generator, which is an MT19937, in the state that init_by_array(key) of
    the reference code (mt19937ar.c) gives; getrandbits(32) is its genrand_int32()."""
    state = [19650218]
    for i in range(1, 624):
        state.append(1812433253 * (state[-1] ^ state[-1] >> 30) + i & WORD)
    i = 1
    for turn in range(624 + 623):
        mixed = state[i - 1] ^ state[i - 1] >> 30
        if turn < 624:
            j = turn % len(key)
            state[i] = (state[i] ^ mixed * 1664525) + key[j] + j & WORD
        else:
            state[i] = (state[i] ^ mixed * 1566083941) - i & WORD
        i += 1
        if i == 624:
            state[0], i = state[623], 1
    state[0] = 0x80000000
    generator = random.Random()
    generator.setstate((3, (*state, 624), None))
    return generator


class Stream:
    """One direction of a connection. Blocks are numbers here, the first byte the lowest."""

    def __init__(self, state: list[int], key: list[int]):
        self.random = mt19937(key)
        self.plain = b""                        # of the block that is not complete yet
        self.start(*state)

    def start(self, a: int, b: int) -> None:
        self.state = a, b
        self.pad = (a | b << 32) ^ self.random.getrandbits(64)

    def decrypt(self, data: bytes) -> bytes:
        plain = bytearray(self.plain)
        begun = len(plain)
        data = bytes(begun) + data              # from the beginning of the block
        for at in range(0, len(data), 8):
            block = data[at:at + 8]
            opened = (int.from_bytes(block, "little") ^ self.pad).to_bytes(8, "little")
            plain += opened[len(plain) - at:len(block)]
            if len(block) == 8:
                key = struct.unpack("<2I", plain[at:])
                self.start(*tea_encrypt(*self.state, key + key))
        self.plain = bytes(plain[len(data) // 8 * 8:])
        return bytes(plain[begun:])


def encrypt_all(streams: list[Stream], data: bytes) -> list[bytes]:
    """The same bytes for many clients. Their TEA, nearly all of the work, runs for all of
    them at once, in about a fifth of the time for a room of six and in less for a lobby."""
    count = len(streams)
    ones = int.from_bytes(b"\1\0\0\0\0\0\0\0" * count, "little")
    mask, sums = WORD * ones, [sum * ones for sum in SUMS]
    plains = [stream.plain + data for stream in streams]
    turns = max(map(len, plains)) // 8          # the most blocks that one completes
    keys = array("Q", b"".join([plain[:8 * turns].ljust(8 * turns, b"\0") for plain in plains]))
    states = array("Q", [a | b << 32 for a, b in (stream.state for stream in streams)])
    now = int.from_bytes(states.tobytes(), "little")
    a, b = now & mask, now >> 32 & mask
    for turn in range(turns):
        now = int.from_bytes(keys[turn::turns].tobytes(), "little")
        k0, k1 = now & mask, now >> 32 & mask
        a, b = tea_encrypt(a, b, (k0, k1, k0, k1), mask, sums)
        states.frombytes((a | b << 32).to_bytes(8 * count, "little"))
    number, size, sealed = int.from_bytes(data, "little"), len(data), []
    for i, (stream, plain) in enumerate(zip(streams, plains)):
        done = len(plain) // 8                  # blocks completed
        own = int.from_bytes(states[i::count].tobytes(), "little") >> 64    # the states after them
        pads = (own ^ stream.random.getrandbits(64 * done)) << 64 | stream.pad
        text = number ^ pads >> 8 * len(stream.plain)
        sealed.append((text & (1 << 8 * size) - 1).to_bytes(size, "little"))
        if done:
            state = own >> 64 * (done - 1) & BLOCK
            stream.state, stream.pad = (state & WORD, state >> 32), pads >> 64 * done & BLOCK
        stream.plain = plain[8 * done:]
    return sealed
