"""The cipher, against a recorded connection of the real client and against its description."""
import struct
import unittest

from tet4server.client.cipher import (SHARE_KEY, encrypt_all, mt19937, streams, tea_decrypt,
                                      tea_encrypt)

# The client's share, and the first bytes that it sent after it had the server's: that was
# 0, 1, ..., 23 as little-endian u16, TEA-encrypted.
CLIENT_SHARE = bytes.fromhex(
    "d33bdf696bac88168ab62b1761a3cd381b62aabf1a11925193e07fbd57b8d564"
    "f6f24c23084ed3aa5ccdf2c3c964fc4a")
FIRST_FRAME = bytes.fromhex(
    "c1db05fd9c919d2755c90dfb61d6361f84a88fcb41745e2eb07cf0a828abba3"
    "ab8017a3409722ad676475f65e3dad9df2ef5b0c95e76dfeeace45a4f3b2030"
    "f320938a8dd1dc27eb9807fcef8e35a80c409124dd8805413ff096144ca5728f"
    "f5823341936d2dd78967cd29ba")


class Reference:
    """One direction, byte by byte."""

    def __init__(self, state, key):
        self.state, self.random = tuple(state), mt19937(key)
        self.start()

    def start(self):
        self.pad = bytearray(struct.pack("<2I", *self.state))
        for place, byte in enumerate(struct.pack("<2I", *(
                self.random.getrandbits(32) for _ in range(2)))):
            self.pad[place] ^= byte
        self.plain = b""

    def encrypt(self, data):
        sealed = bytearray()
        for byte in data:
            sealed.append(byte ^ self.pad[len(self.plain)])
            self.plain += bytes([byte])
            if len(self.plain) == 8:
                self.state = tea_encrypt(*self.state, struct.unpack("<2I", self.plain) * 2)
                self.start()
        return bytes(sealed)


class CipherTest(unittest.TestCase):
    def test_the_recorded_connection(self):
        server_share = b"".join(struct.pack("<2I", *tea_encrypt(a, b, SHARE_KEY)) for a, b in
                                struct.iter_unpack("<2I", struct.pack("<24H", *range(24))))
        client, _ = streams(CLIENT_SHARE, server_share)
        plain = client.decrypt(FIRST_FRAME)
        self.assertEqual(plain[:12].hex(), "00000068" + b"XLBP".hex() + "0365c03a")     # AuthToS
        self.assertIn(b"TicketAuthByMemberId", plain)

    def test_primitives(self):
        # The first number of the reference mt19937ar.c for its own example's key.
        self.assertEqual(mt19937([0x123, 0x234, 0x345, 0x456]).getrandbits(32), 1067595299)
        self.assertEqual(tea_decrypt(*tea_encrypt(1, 2, SHARE_KEY), SHARE_KEY), (1, 2))

    def test_many_streams_in_uneven_pieces(self):
        shares = [(bytes([n]) * 48, bytes(range(n, n + 48))) for n in range(9)]
        sent, read = ([streams(*pair)[1] for pair in shares] for _ in range(2))
        reference = [Reference(stream.state, key) for stream, key in zip(sent, map(_key, shares))]
        for n in range(9):                          # each at another place of its block
            self.assertEqual(encrypt_all([sent[n]], bytes(n)), [reference[n].encrypt(bytes(n))])
            read[n].decrypt(Reference(read[n].state, _key(shares[n])).encrypt(bytes(n)))
        for size in (5, 0, 100, 1, 64, 7, 300):
            data = bytes(n % 251 for n in range(size))
            sealed = encrypt_all(sent, data)
            self.assertEqual(sealed, [each.encrypt(data) for each in reference])
            self.assertEqual([each.decrypt(text) for each, text in zip(read, sealed)], [data] * 9)


def _key(shares):
    """The part of the shared numbers that seeds the server's MT19937."""
    client, server = ([word for block in struct.iter_unpack("<2I", share)
                       for word in tea_decrypt(*block, SHARE_KEY)] for share in shares)
    return [a ^ b for a, b in zip(client, server)][2:6]


if __name__ == "__main__":
    unittest.main()
