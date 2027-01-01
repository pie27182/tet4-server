"""The table of messages, against bytes that the real client sent."""
import unittest

from tet4server.client.codec import LAYOUTS, MESSAGES, Message, ProtocolError, pack

# As the client sent them, with a test account.
AUTH = bytes.fromhex(
    "0365c03a00000000000000000000000474657374000000000000000000000000000000045445543400"
    "0000204141414141414141414141414141414141414141414141414141414141414141000000145469"
    "636b65744175746842794d656d6265724964")
CREATE_ROOM = bytes.fromhex(
    "0ca9895a0000000474657374000000000000000000000011c7e0bab9c7d120c7cfb7e7b5c7bcbcbfe4"
    "0000000000000000000000000000000147000000000000000454455434000000000000000131")
EXIT_ROOM = bytes.fromhex("0510821a0000000000000000000000047465737400000000")
SELECT = bytes.fromhex("05740f6a0000000100000006434f4d4d4f4e")


class CodecTest(unittest.TestCase):
    def test_messages_of_the_client(self):
        for layer, body, name, some in (
                (0, AUTH, "AuthToS", dict(ticket="A" * 32, method="TicketAuthByMemberId")),
                (0, CREATE_ROOM, "Channel_CreateRoomToS",
                 dict(member="test", title="행복한 하루되세요", options="", k200e="G")),
                (0, EXIT_ROOM, "Room_ExitRoomToS", dict(member="test")),
                (None, SELECT, "CDS_ReqSelect", dict(transaction=1, table="COMMON"))):
            message = Message(layer, body)
            self.assertEqual(message.name, name)
            fields = vars(message.fields())
            self.assertEqual({key: fields[key] for key in some}, some)
            if name != "Channel_CreateRoomToS":     # the client left out its last fields
                self.assertEqual(pack(name, **fields), message)
        self.assertEqual(Message(0, AUTH).fields().key.member, "test")

    def test_the_table(self):
        self.assertEqual(len(MESSAGES), sum(any(layout.id) for layout in LAYOUTS.values()))
        for name, layout in LAYOUTS.items():
            with self.subTest(name):                # every one packs, and reads itself again
                body = pack(name).body
                self.assertEqual(layout.unpack(body, 4), (layout.zero(), len(body)))

    def test_basic_data_names_its_destination_and_combo_as_the_web_client_reads_them(self):
        fields = list(LAYOUTS["Room_OrderTypeBasicDataTetris"].fields)
        self.assertEqual(fields[5], "_5")
        self.assertEqual(fields[-1], "to")

    def test_text_that_is_not_text(self):
        name = b"\xff\x80abc".decode("cp949", "surrogateescape")
        self.assertEqual(pack("Room_ReqBanishMemberToS", member=name).fields().member, name)

    def test_what_does_not_fit(self):
        for cut in (5, 30, len(AUTH) - 1):
            with self.assertRaises(ProtocolError):
                Message(0, AUTH[:cut]).fields()
        with self.assertRaises(ProtocolError):      # a list longer than the message
            Message(3, pack("Room_OrderTypeLetsGameStartTetris").body[:4] + b"\0" + b"\xff" * 40
                    ).fields()
        with self.assertRaises(KeyError):
            pack("AuthToC", no_such_field=1)

    def test_the_log_does_not_have_the_ticket(self):
        self.assertNotIn("AAAA", str(Message(0, AUTH)))


if __name__ == "__main__":
    unittest.main()
