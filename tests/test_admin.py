"""Operator grants through a second connection to the server's SQLite file."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from tet4server import admin, server
from tet4server.client import channel
from tet4server.settings import START_POINTS

from .support import PlayersTest


class AdminTest(PlayersTest):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "tet4.db"
        store = server.listening(1, server.parse(["--host", self.host, "--db", str(self.path)]))
        self.lobby = await store.__aenter__()
        self.addAsyncCleanup(store.__aexit__, None, None, None)

    def command(self, *args: str) -> str:
        with redirect_stdout(io.StringIO()) as output:
            admin.main(["--db", str(self.path), *args])
        return output.getvalue()

    async def test_online_grants(self):
        alice = await self.player("alice", "Alice")
        bob = await self.player("bobby", "Bobby")
        with self.lobby.changing("alice") as [profile]:
            profile.earned = 12

        self.command("grant-tp", "Alice", "500")
        self.command("grant-item", "Alice", "PF0TT10015C001")
        self.command("grant-cubes", "Alice", "3")
        channel.call_the_roll(self.lobby)

        points = await alice.lobby.hear("Shop_ChangePointInfoToC")
        self.assertEqual(points.amount, START_POINTS + 500)
        inventory = await alice.lobby.hear("Shop_GetInventoryInfoToC")
        self.assertEqual([(item.code, item.count) for item in inventory.items.items],
                         [("T10015", 1)])
        cubes = await alice.lobby.hear("Channel_GaeaPrizeDataSvcKorToC")
        self.assertEqual((cubes.event, cubes.value), (0xDA, 3))
        bob.lobby.say("Shop_GetPointInfoToS", kind="TP")
        self.assertEqual((await bob.lobby.hear("Shop_GetPointInfoToC")).amount, START_POINTS)
        self.assertEqual(self.lobby.players["alice"].profile.earned, 12)
        self.assertEqual(json.loads(self.command("show", "Alice"))["cubes"], 3)
        self.assertEqual(self.lobby.database.grants_since(0), [
            (1, "alice", "grant-tp"), (2, "alice", "grant-item"), (3, "alice", "grant-cubes")])

    async def test_setting_a_school(self):
        alice = await self.player("alice", "Alice")
        self.command("set-school", "Alice", "서울고등학교", "7")
        alice.lobby.say("Channel_OrderTypeGetDisplayMemberInfoTetrisToS", member="Alice", kind=4)
        shown = await alice.lobby.hear("Channel_OrderTypeGetDisplayMemberInfoTetrisToC")
        self.assertEqual((shown.profile.school.name, shown.profile.school.rank),
                         ("서울고등학교", 7))
        self.command("set-school", "Alice", "", "0")
        self.assertEqual((self.lobby.database.profile("alice").school,
                          self.lobby.database.profile("alice").school_rank), ("", 0))
        for args in (("set-school", "Alice", "Seoul", "-1"),
                     ("set-school", "Alice", "Seoul", "4294967296")):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.command(*args)

    async def test_refused_grants_are_rolled_back(self):
        await self.player("alice", "Alice")
        with self.lobby.changing("alice") as [profile]:
            profile.points = admin.MAX_BALANCE
        for args in (("grant-item", "Alice", "PF0TT10016C001"),
                     ("grant-tp", "Alice", "1"), ("grant-tp", "Bobby", "1"),
                     ("grant-cubes", "Alice", "-1")):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.command(*args)
        profile = self.lobby.database.profile("alice")
        self.assertEqual((profile.points, profile.cubes, profile.items), (admin.MAX_BALANCE, 0, {}))
        self.assertEqual(self.lobby.database.grants_since(0), [])


class AdminPathTest(unittest.TestCase):
    def test_missing_database_is_not_created(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "missing.db"
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                admin.main(["--db", str(path), "grant-tp", "Alice", "1"])
            self.assertFalse(path.exists())
