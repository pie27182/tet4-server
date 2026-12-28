"""Browsers: the files of their client, and players who come through a WebSocket."""
import asyncio
import json
import tempfile
from pathlib import Path

from tet4server.client.codec import U32, Message, pack
from tet4server.client.connection import read_frame
from tet4server.settings import ACCOUNTS_PORT, DIRECTORY_PORT, WEB_PORT

from .support import TIMEOUT, ServerTest, web_socket


class WebTest(ServerTest):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "secret").write_text("not for everyone")
        (self.folder / "site").mkdir()
        (self.folder / "site" / "index.html").write_text("<title>Tetris</title>")
        (self.folder / "site" / "big.js").write_bytes(b"/" * 200_000)
        self.options = ["--web", str(self.folder / "site")]
        await super().asyncSetUp()

    async def ask(self, reader, writer, path: str, method: str = "GET", **headers) -> tuple:
        lines = "".join(f"{name.replace('_', '-')}: {value}\r\n" for name, value in headers.items())
        writer.write(f"{method} {path} HTTP/1.1\r\n{lines}\r\n".encode())
        head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT)).decode()
        headers = dict(line.split(": ") for line in head.split("\r\n")[1:] if line)
        size = int(headers.get("Content-Length", 0)) if method == "GET" else 0
        return int(head.split()[1]), headers, await reader.readexactly(size)

    async def test_files(self):
        """All of them through one connection."""
        reader, writer = await asyncio.open_connection(self.host, WEB_PORT)
        self.addCleanup(writer.close)
        status, headers, page = await self.ask(reader, writer, "/")
        self.assertEqual((status, page), (200, b"<title>Tetris</title>"))
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        status, _, _ = await self.ask(reader, writer, "/", If_None_Match=headers["ETag"])
        self.assertEqual(status, 304)
        status, headers, script = await self.ask(reader, writer, "/big.js?1")
        self.assertEqual((status, len(script)), (200, 200_000))
        self.assertEqual(headers["Content-Type"], "text/javascript")
        status, headers, _ = await self.ask(reader, writer, "/big.js", "HEAD")
        self.assertEqual((status, headers["Content-Length"]), (200, "200000"))
        _, _, table = await self.ask(reader, writer, "/messages.txt")
        self.assertIn(b"\nChatting_ChatStringToS ", table)
        for path in "/nothing", "/../secret", "/%2e%2e/secret", "//etc/passwd", "/15001":
            self.assertEqual((await self.ask(reader, writer, path))[0], 404, path)

    async def test_what_is_no_request(self):
        reader, writer = await asyncio.open_connection(self.host, WEB_PORT)
        self.addCleanup(writer.close)
        writer.write(b"\x16\x03\x01\r\n\r\n")
        self.assertEqual(await asyncio.wait_for(reader.read(), TIMEOUT), b"")

    async def test_accounts_and_the_directory(self):
        reader, writer = await web_socket(self, ACCOUNTS_PORT)
        request = dict(op="register", name="alice", password="test-pass-1", gender="F")
        writer.write(json.dumps(request).encode() + b"\n")
        reply = json.loads(await asyncio.wait_for(reader.readline(), TIMEOUT))
        self.assertTrue(reply["ok"])
        reader, writer = await web_socket(self, DIRECTORY_PORT)
        body = pack("CDS_ReqSelect", transaction=1, table="COMMON").body
        writer.write(U32.pack(len(body)) + body)
        message = Message(None, await asyncio.wait_for(read_frame(reader), TIMEOUT))
        self.assertEqual(message.fields().rows[0][4], "15001")

    async def test_one_room_for_both_kinds_of_players(self):
        alice = await self.player("alice", browser=True)
        bob = await self.player("bobby")
        await alice.create_room()
        await bob.join_room(1)
        for one, other in (alice, bob), (bob, alice):
            one.room.say("Chatting_ChatStringToS", role="v4e", member=one.name, k41e="가" * 100)
            for each in one, other:
                heard = await each.room.hear("Chatting_ChatStringToC")
                self.assertEqual((heard.member, heard.k41e), (one.name, "가" * 100))
        alice.room.close()
        self.assertEqual((await bob.room.hear("Room_DeleteMemberToC")).member, "alice")
