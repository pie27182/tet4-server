"""The server as a program: its processes, a stop, many players, an older version's database."""
import asyncio
import json
import os
import signal
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from tet4server.client.codec import U32, Message, pack
from tet4server.client.connection import read_frame
from tet4server.database import Database
from tet4server.rules.profile import Item
from tet4server.settings import DIRECTORY_PORT
from tet4server.upgrade import upgrade

from .support import PlayersTest

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(os.name == "nt", "a process cannot be asked to stop there")
class ProgramTest(PlayersTest):
    async def start(self, *options: str) -> None:
        self.process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tet4server", "--host", self.host, *options, cwd=ROOT,
            stderr=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.end, self.process)

    async def end(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is None:
            process.kill()
        await process.communicate()

    async def log(self, text: str, count: int = 1) -> None:
        """Wait until the log has said it so many times."""
        while count:
            line = (await asyncio.wait_for(self.process.stderr.readline(), 20)).decode()
            self.assertTrue(line, f"stopped before {text!r}")
            count -= text in line

    async def test_two_channels_and_a_stop_during_a_game(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tet4.db"
            await self.start("--db", str(path), "--channels", "2")
            await self.log("ready", 2)
            alice, bob = await self.in_room("alice", "bobby")
            carol = await self.player("carol", channel=2)
            reader, writer = await asyncio.open_connection(self.host, DIRECTORY_PORT)
            body = pack("CDS_ReqSelect", transaction=1, table="COMMON").body
            writer.write(U32.pack(len(body)) + body)
            channels = Message(None, await read_frame(reader)).fields().rows
            writer.close()
            self.assertEqual([(row[4], row[8]) for row in channels],
                             [("15001", "2"), ("15003", "1")])

            alice.room.say("Room_OrderTypeLetsGameStartTetris", teams=[0] * 6,
                           players=["alice", "bobby", "", "", "", ""])
            await alice.room.hear("Room_OrderTypeLetsGameStartOkTetris")
            self.process.send_signal(signal.SIGTERM)
            for player in alice, bob, carol:                    # it says so, and waits for them
                self.assertTrue((await player.lobby.hear("Channel_BanishToC")).reason)
                player.lobby.close()
            await self.log("stopped", 2)
            self.assertEqual(await asyncio.wait_for(self.process.wait(), 10), 0)
            with closing(Database(path).db) as db:              # nobody lost, and all have gone
                for name, profile in db.execute("SELECT nickname, profile FROM players"):
                    record = json.loads(profile).get("record", {})
                    self.assertEqual(record.get("losses", 0), 0, name)
                self.assertEqual(db.execute("SELECT * FROM places").fetchall(), [])

    async def test_the_load_test(self):
        await self.start()
        await self.log("ready")
        tool = await asyncio.create_subprocess_exec(
            sys.executable, "tools/loadtest.py", "--host", self.host, "--players", "6",
            "--seconds", "1", cwd=ROOT, stdout=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.end, tool)
        output, _ = await asyncio.wait_for(tool.communicate(), 30)
        self.assertIn(b"pieces/s delivered", output)

    async def test_a_port_in_use(self):
        await self.start()
        await self.log("ready")
        first = self.process
        await self.start()
        await self.log("ERROR")
        self.assertEqual(await asyncio.wait_for(self.process.wait(), 10), 1)
        first.send_signal(signal.SIGINT)
        self.assertEqual(await asyncio.wait_for(first.wait(), 10), 0)


class UpgradeTest(unittest.TestCase):
    TABLES = """
        CREATE TABLE accounts (name TEXT, salt BLOB, hash BLOB, created REAL);
        CREATE TABLE single_mode (name TEXT, mode INTEGER, plays INTEGER, top TEXT);
        CREATE TABLE wallets (name TEXT, points INTEGER, items TEXT, title TEXT, emblem TEXT{});
        INSERT INTO accounts VALUES ('alice', x'01', x'02', 0);"""

    def upgraded(self, script: str) -> Database:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "tet4.db"
        with closing(sqlite3.connect(self.path)) as old:
            old.executescript(script)
        for _ in range(2):                                      # the second does nothing
            upgrade(self.path)
        self.assertEqual({path.name for path in self.path.parent.iterdir()},
                         {"tet4.db", "tet4.db.old"})
        database = Database(self.path)
        self.addCleanup(database.db.close)
        return database

    def test_version_0_1_6(self):
        nickname = "테트zed".encode("cp949").decode("latin-1")
        columns = ", record TEXT, cubes INTEGER, gifts TEXT"
        database = self.upgraded(self.TABLES.format(columns) + f"""
            CREATE TABLE nicknames (account TEXT, nickname TEXT);
            CREATE TABLE reports (time REAL, channel INTEGER, reporter TEXT, reported TEXT,
                                  reason TEXT, chat TEXT);
            INSERT INTO accounts VALUES ('bob', x'03', x'04', 0);
            INSERT INTO nicknames VALUES ('alice', '{nickname}');
            INSERT INTO single_mode VALUES ('{nickname}', 1, 3, '[[7000, "2026.12.27"]]');
            INSERT INTO reports VALUES (1.5, 1, 'bob', 'alice', 'abuse', '[]');
            INSERT INTO wallets VALUES ('{nickname}', 750,
                '[{{"code": "T10020", "start": 1, "end": 0, "count": 2}},
                  {{"code": "T90002", "start": 1, "end": 4102444799, "count": 1}}]', '', '',
                '{{"rating": 2000, "wins": 3, "losses": 1, "best_grade": 1, "pieces": 9}}', 2,
                '[{{"id": 5, "code": "PF0HT10005D003", "received": 4000000000, "sender": "bob",
                    "message": "{"안녕".encode("cp949").decode("latin-1")}"}}]');""")
        self.assertEqual(database.account_of("테트zed"), "alice")
        self.assertEqual(database.password("bob"), (b"\3", b"\4"))
        alice = database.profile("alice")
        self.assertEqual((alice.points, alice.cubes, alice.record.rating, alice.record.plays,
                          alice.solo[1].plays, alice.solo[1].top),
                         (750, 2, 2000, 4, 3, [[7000, "2026.12.27"]]))
        self.assertEqual(alice.items, {"T10020": Item(1, 0, 2), "T90002": Item(1, 4102444799, 2)})
        self.assertEqual([(gift.sender, gift.message) for gift in alice.gifts], [("bob", "안녕")])
        self.assertEqual(database.rank(1, alice), (1, 1))
        self.assertEqual(len(database.db.execute("SELECT * FROM reports").fetchall()), 1)

    def test_version_0_1_0(self):
        database = self.upgraded(self.TABLES.format("") + """
            INSERT INTO wallets VALUES ('alice', 1230, '[]', '', '');""")
        alice = database.profile(database.account_of("alice"))
        self.assertEqual((alice.points, alice.record.rating, alice.gifts), (1230, 0, []))


if __name__ == "__main__":
    unittest.main()
