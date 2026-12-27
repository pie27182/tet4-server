"""Accounts, tickets, the account service, the login check on the channel and game
sockets, and nicknames."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tet4server import server
from tet4server.config import FAILED_LOGINS_PER_MINUTE, START_POINTS
from tet4server.protocol import codec
from tet4server.protocol.codec import Message, pack
from tet4server.server import Ports, Services
from tet4server.services.accounts import AccountService
from tet4server.storage import AccountError, Database

from tests.support import TIMEOUT, Player, SecureClient

# Cmd_AuthToS as the client sent it, account "test", ticket "A" * 32.
AUTH_CAPTURED = bytes.fromhex(
    "0365c03a00000000000000000000000474657374000000000000000000000000000000045445543400"
    "0000204141414141414141414141414141414141414141414141414141414141414141000000145469"
    "636b65744175746842794d656d6265724964")


def auth(name: str, ticket: str) -> Message:
    return pack("AuthToS", key=dict(member=name, game_id=b"TET4"), ticket=ticket,
                method=b"TicketAuthByMemberId")


class AuthTest(unittest.TestCase):
    def test_account_and_ticket_from_the_captured_request(self):
        request = codec.unpack("AuthToS", AUTH_CAPTURED)
        self.assertEqual((request["key"]["member"], request["key"]["game_id"],
                          request["ticket"], request["method"]),
                         (b"test", b"TET4", b"A" * 32, b"TicketAuthByMemberId"))
        self.assertEqual(auth("test", "A" * 32).body, AUTH_CAPTURED)


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "tet4.db")
        self.addCleanup(self.db.close)

    def test_register_login_and_tickets(self):
        first = self.db.register("alice", "correct horse")
        second = self.db.login("alice", "correct horse")
        self.assertEqual((len(first), len(second)), (32, 32))
        self.assertTrue(self.db.check_ticket("alice", second))
        self.assertFalse(self.db.check_ticket("bob", second))
        self.assertFalse(self.db.check_ticket("alice", "x" * 32))

    def test_refusals(self):
        self.db.register("alice", "correct horse")
        for name, password in [("alice", "correct horse"), ("Al", "correct horse"),
                               ("bob", "short")]:
            with self.subTest(name=name), self.assertRaises(AccountError):
                self.db.register(name, password)
        for name, password in [("alice", "wrong password"), ("nobody", "correct horse")]:
            with self.subTest(name=name), self.assertRaises(AccountError):
                self.db.login(name, password)

    def test_nicknames(self):
        db = self.db
        for name in ("alice", "bob"):
            db.register(name, "correct horse")
        db.save_single_mode("alice", 0, 1, [(500, "2026.01.01")])
        self.assertFalse(db.rename("alice", "bob"))
        self.assertTrue(db.rename("alice", "Zed1"))
        self.assertEqual([db.nickname(n) for n in ("alice", "bob")], ["Zed1", "bob"])
        self.assertEqual([db.known(n) for n in ("alice", "Zed1", "bob")], [False, True, True])
        self.assertEqual([len(db.load_single_mode(n)) for n in ("alice", "Zed1")], [0, 1])
        # The account's name stays its own: no one else may take it, its player may again.
        db.login("alice", "correct horse")
        self.assertFalse(db.rename("bob", "alice"))
        self.assertTrue(db.rename("bob", "zed2"))
        with self.assertRaises(AccountError):
            db.register("zed2", "correct horse")
        self.assertTrue(db.rename("alice", "alice"))
        self.assertEqual(len(db.load_single_mode("alice")), 1)

    def test_expired_ticket(self):
        ticket = self.db.register("alice", "correct horse")
        self.db._run("UPDATE tickets SET expires = 0")
        self.assertFalse(self.db.check_ticket("alice", ticket))


class AccountServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_attempts_are_limited(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = AccountService(Database(Path(tmp) / "tet4.db"))
            bad = json.dumps({"op": "login", "name": "x", "password": "y" * 8}).encode()
            replies = [await service.answer("10.0.0.1", bad)
                       for _ in range(FAILED_LOGINS_PER_MINUTE + 1)]
            self.assertEqual(replies[-1]["error"], "too many attempts, wait a minute")
            self.assertEqual((await service.answer("10.0.0.1", b"{}"))["ok"], False)
            service.db.close()


class LoginTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.services = await Services(ports=Ports(0, 0, 0, 0, 0),
                                       db=Path(tmp.name) / "tet4.db").start()
        self.addAsyncCleanup(self.services.close)

    async def account_request(self, **request) -> dict:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.services.ports.accounts)
        writer.write(json.dumps(request).encode() + b"\n")
        reply = json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT))
        writer.close()
        await writer.wait_closed()
        return reply

    async def auth_result(self, client: SecureClient, request: Message) -> int:
        await client.send(request)
        reply = await client.receive()
        return codec.unpack("AuthToC", reply.body)["login_result"]

    async def test_only_a_valid_ticket_logs_in(self):
        reply = await self.account_request(op="register", name="test", password="correct horse")
        self.assertTrue(reply["ok"])
        self.assertFalse((await self.account_request(op="login", name="test",
                                                     password="wrong one"))["ok"])

        refused = await SecureClient.connect(self.services.ports.channel)
        self.assertEqual(await self.auth_result(refused, Message(0, AUTH_CAPTURED)), 1)
        self.assertTrue(await refused.closed())
        await refused.close()

        channel = await SecureClient.connect(self.services.ports.channel)
        self.addAsyncCleanup(channel.close)
        self.assertEqual(await self.auth_result(channel, auth("test", reply["ticket"])), 0)
        # Another account's name is refused on the logged-in connection.
        await channel.send(pack("Channel_GetUserIdByMemberIdToS", member=b"other"))
        self.assertTrue(await channel.closed())

    async def test_game_socket_needs_a_logged_in_member(self):
        game = await SecureClient.connect(self.services.ports.game)
        await game.send(pack("Room_EnterRoomToS", room=1, options=b"N000S", member=b"test"))
        self.assertTrue(await game.closed())
        await game.close()

    async def test_the_nickname_change_item(self):
        async def enter(op: str, player: Player) -> None:
            reply = await self.account_request(op=op, name=player.login.decode(),
                                               password="correct horse")
            await player.enter_channel(reply["ticket"].encode())

        alice, bob, again = (Player(self, name, self.services.ports)
                             for name in (b"alice", b"bob", b"alice"))
        await enter("register", alice)
        await enter("register", bob)
        change = pack("Channel_OrderTypeChangeUserIdTetrisToS", member=b"Zed1")
        shop = self.services.lobby.shop
        await alice.channel.send(change)                # she has no such item yet
        reply = await alice.until(alice.channel, "Channel_OrderTypeChangeUserIdTetrisToC")
        self.assertEqual(reply["result"], 1)
        await shop.earn(b"alice", 10_000)
        self.assertTrue(await shop.buy(b"alice", "PF0HT10020C001", 1))

        checked = []
        for name in (b"alice", b"bob", b"a-b-c", "테트".encode("cp949"), b"Zed1"):
            await alice.channel.send(pack("Channel_CheckUserIdToS", member=name))
            checked.append((await alice.until(alice.channel, "Channel_CheckUserIdToC"))["result"])
        self.assertEqual(checked, [1, 1, 1, 0, 0])
        await alice.channel.send(change)                # the client asks twice
        await alice.channel.send(change)
        reply = await alice.until(alice.channel, "Channel_OrderTypeChangeUserIdTetrisToC")
        self.assertEqual((reply["old"], reply["member"], reply["result"]), (b"alice", b"Zed1", 0))
        alice.name = reply["member"]
        own = await alice.until(alice.channel, "Channel_GetMemberInfoToC")
        self.assertEqual(own["member"], b"Zed1")
        self.assertEqual(
            [(await bob.until(bob.channel, news))["member"]
             for news in ("Channel_DeleteMemberToC", "Channel_AddMemberToC")], [b"alice", b"Zed1"])
        wallet = shop.wallet(b"Zed1")
        self.assertEqual((wallet.points, wallet.items), (START_POINTS + 10_000 - 4800, {}))

        # Into the next channel the client goes with the nickname it knows; when she logs in
        # another time, with the account's name still, it is told the nickname.
        await enter("login", alice)
        await enter("login", again)
        self.assertEqual(again.name, b"Zed1")
        await again.create_room()
        await again.enter_game(1)


class PresenceTest(unittest.IsolatedAsyncioTestCase):
    @mock.patch.object(server, "PRESENCE_CHECK", 0.05)
    async def test_logging_in_in_another_channel_ends_the_older_login(self):
        # Two channels sharing the database, as two processes would: alice logs in to
        # channel 1, then again to channel 2; channel 1 closes her older login.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tet4.db"
            accounts = Database(path)
            self.addCleanup(accounts.close)
            first_ticket = accounts.register("alice", "correct horse")
            second_ticket = accounts.login("alice", "correct horse")
            channels = []
            for number in (1, 2):
                channel = await server.Channel(number, "127.0.0.1", "127.0.0.1",
                                               Ports(0, 0, 0, 0, 0), path).start()
                self.addAsyncCleanup(channel.close)
                channels.append(channel)

            async def enter(channel: server.Channel, ticket: str) -> SecureClient:
                player = Player(self, b"alice", Ports(channel=channel.endpoint.port))
                await player.enter_channel(ticket.encode())
                return player.channel

            older = await enter(channels[0], first_ticket)
            await enter(channels[1], second_ticket)
            with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
                while True:                      # until channel 1 closes it
                    await older.receive()
            for _ in range(50):
                if not channels[0].lobby.players:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(list(channels[0].lobby.players), [])
            self.assertEqual(list(channels[1].lobby.players), [b"alice"])


if __name__ == "__main__":
    unittest.main()
