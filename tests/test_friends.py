"""Friends and whispers between the server and the game (tools/friends.py)."""
import asyncio
import struct
import sys
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

from tet4server.accounts import Accounts
from tet4server.database import Database
from tet4server.server import guard

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import client
import friends


class Game:
    """What Tet4.exe has to do with the two files and the window. It is its own process, too."""

    def __init__(self, folder: Path):
        self.folder, self.said, self.last, self.ended = folder, asyncio.Queue(), 0, None
        self.head = b""

    def start(self, addresses: str) -> "Game":
        self.head = (self.folder / "social.runtime.bin").read_bytes()
        self.news = asyncio.Queue()
        self.looking = asyncio.create_task(self.look())
        return self

    def poll(self) -> int | None:
        return self.ended

    async def mailbox(self):
        yield 0x1234
        while True:
            yield await self.said.get()

    def say(self, what: int, name: str = "", text: bytes = b"") -> None:
        self.said.put_nowait(struct.pack("<I16s64s513s", what, self.head[8:],
                                         name.encode("cp949"), text))

    async def hear(self) -> tuple[int, bytes]:
        return await self.news.get()

    async def look(self) -> None:
        while self.ended is None:
            try:
                news = (self.folder / "social.response.bin").read_bytes()
                session, number, kind, size = struct.unpack("<4x16s3I", news[:32])
                if (news[:4] + session, size) != (b"HSM1" + self.head[8:], len(news) - 32):
                    number = self.last                  # another game's, or not whole yet
            except (OSError, struct.error):
                number = self.last
            if number != self.last:
                self.last = number
                self.say(0x63, text=struct.pack("<I", number))
                if kind:
                    self.news.put_nowait((kind, news[32:]))
            await asyncio.sleep(0.01)


def name_in(record: bytes) -> str:
    return record[21:42].rstrip(b"\0").decode("cp949")


class FriendsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.database = Database()
        self.addCleanup(self.database.db.close)
        server = await asyncio.start_server(partial(guard, Accounts(self.database).serve),
                                            "127.0.0.1", 0)
        self.addCleanup(server.close)
        patch = mock.patch.object(friends, "ACCOUNTS_PORT", server.sockets[0].getsockname()[1])
        patch.start()
        self.addCleanup(patch.stop)

    async def play(self, account: str, nickname: str, folder: Path | None = None
                   ) -> tuple[Game, asyncio.Task]:
        if not folder:
            new = tempfile.TemporaryDirectory()
            self.addCleanup(new.cleanup)
            folder = Path(new.name)
        game = Game(folder)
        self.database.add_account(account, b"", b"", "F")
        self.database.rename(account, nickname)
        with mock.patch.multiple(friends, wine_mailbox=game.mailbox, windows_mailbox=game.mailbox):
            launcher = asyncio.create_task(friends.attend(
                game.folder, game.start, "127.0.0.1", False, account,
                self.database.new_ticket(account)))
            while not game.head:
                await asyncio.sleep(0.01)
        self.assertEqual(game.head[:8], b"HSM1\x34\x12\0\0")
        return game, launcher

    async def test_between_the_server_and_the_game(self):
        (alice, launcher), (bob, _) = await self.play("alice", "앨리스"), await self.play("bob", "Bob")
        await asyncio.sleep(0.5)                                # both are connected
        alice.say(1, "Bob")
        kind, record = await alice.hear()
        self.assertEqual((kind, name_in(record)), (6, "Bob"))
        kind, record = await bob.hear()
        self.assertEqual((kind, len(record), name_in(record)), (4, 0x56, "앨리스"))
        bob.say(5, "앨리스")
        self.assertEqual(await bob.hear(), (5, record))
        kind, record = await bob.hear()
        self.assertEqual((kind, len(record), name_in(record)), (1, 0x7C, "앨리스"))
        self.assertEqual((await alice.hear())[0], 1)

        alice.say(4, "Bob", "안녕".encode("cp949"))
        kind, record = await bob.hear()
        self.assertEqual((kind, len(record), name_in(record)), (3, 0x1054, "앨리스"))
        self.assertEqual(record[84:].rstrip(b"\0").decode("cp949"), "안녕")
        bob.say(2, "앨리스")
        self.assertEqual([(await game.hear())[0] for game in (alice, bob)], [2, 2])

        alice.ended = 0
        await asyncio.wait_for(launcher, 5)
        self.assertEqual(list(alice.folder.iterdir()), [])
        alice.say(4, "Bob", b"nobody is there to hear this")

    async def test_two_games_of_one_folder(self):
        alice, launcher = await self.play("alice", "Alice")
        bob, _ = await self.play("bob", "Bobby", alice.folder)
        self.assertNotEqual(alice.head, bob.head)
        await asyncio.sleep(1)                                  # both are connected
        alice.say(1, "Bobby")
        self.assertEqual([(await game.hear())[0] for game in (alice, bob)], [6, 4])
        alice.say(1, "Bobby")                                   # asked again, told again
        self.assertEqual((await alice.hear())[0], 6)
        await asyncio.sleep(0.5)
        self.assertTrue(bob.news.empty())                       # its window is still open
        patch = mock.patch.object(friends, "AGAIN", 0)
        patch.start()
        self.addCleanup(patch.stop)
        alice.say(1, "Bobby")
        self.assertEqual([(await game.hear())[0] for game in (alice, bob)], [6, 5])
        kind, record = await bob.hear()                         # but as a new one
        self.assertEqual((kind, name_in(record)), (4, "Alice "))
        bob.say(5, "Alice ")
        self.assertEqual([(await game.hear())[0] for game in (bob, bob, alice)], [5, 1, 1])
        bob.say(6, "Alice")                                     # not asked any more: no answer

        bob.head, own = bob.head[:8] + bytes(16), bob.head
        bob.say(2, "Alice")                                     # not from this session
        bob.head = own
        for number in range(3):
            alice.say(4, "Bobby", b"%d" % number)
            bob.say(4, "Alice", b"%d" % number)
            for game in alice, bob:
                kind, record = await game.hear()
                self.assertEqual((kind, record[84:].rstrip(b"\0")), (3, b"%d" % number))
        alice.say(1, "Alice")
        bob.say(1, "nobody")
        for game, text in (alice, b"Alice is you"), (bob, b"nobody is not a player"):
            kind, record = await game.hear()
            self.assertEqual((kind, name_in(record), record[84:].rstrip(b"\0")),
                             (3, "[Friends]", text))
        alice.ended = 0
        await asyncio.wait_for(launcher, 5)
        bob.say(4, "Alice", b"hi")
        self.assertEqual((await bob.hear())[0], 3)              # its files are still there

    def test_where_a_friend_is(self):
        def place(**where) -> tuple:
            record = friends.friend("Bob", 7, "M", 26000, **where)
            self.assertEqual(record[:21].rstrip(b"\0"), b"7")
            self.assertEqual(struct.unpack_from("<cxxxI", record, 0x40), (b"M", 26000))
            online, room, channel = struct.unpack_from("<cxH31s", record, 0x48)
            return (online, room, channel.rstrip(b"\0"), record[0x6B:0x6C],
                    record[0x6C:0x71].split(b"\0")[0].decode("cp949", "ignore"), record[0x71:0x72])

        self.assertEqual(place(), (b"0", 0, b"TET40015A001", b"\0", "", b"\0"))
        self.assertEqual(place(channel=2)[:4], (b"1", 0, b"TET40015A002", b"\0"))
        self.assertEqual(place(channel=1, room=100, options="R000NNF"),
                         (b"1", 100, b"TET40015A001", b"R", "100", b"\0"))
        self.assertEqual(place(channel=1, room=0, options="N000S"),
                         (b"1", 101, b"TET40015A001", b"N", "싱글", b"\0"))

    def test_the_program_for_wine(self):
        program = client.machine_code(Path(friends.__file__).with_name("mailbox.asm"))
        self.assertEqual(program[:2] + program[4:8], b"MZPE\0\0")
        self.assertEqual(struct.unpack_from("<I", program, 0x54), (len(program),))
        window = struct.pack("<I", 0x400000 + len(program) - 4)
        self.assertEqual(program.count(window), 2)      # Windows may write how much was written
                                                        # before it reads what: not to the same

    @unittest.skipUnless(client.WINDOWS, "it is a window of Windows")
    async def test_the_window(self):
        import ctypes
        mailbox = friends.windows_mailbox()
        window, sent = await anext(mailbox), b"a record from the game"
        data = struct.pack("NLP", 1, len(sent), ctypes.cast(sent, ctypes.c_void_p).value)
        taken = await asyncio.to_thread(ctypes.windll.user32.SendMessageW,
                                        ctypes.c_void_p(window), 0x4A, None, data)
        self.assertEqual((taken, await anext(mailbox)), (1, sent))


if __name__ == "__main__":
    unittest.main()
