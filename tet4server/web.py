"""The door for browsers: the files of the browser client, and WebSockets to the other services,
as a browser can open no other socket.

A WebSocket to /15001 is a connection to port 15001, and so on for every channel: a browser needs
this one address. The service reads and writes the same bytes as ever; what it writes at once
comes as one message. /messages.txt is the server's own table of messages, for the client to read
them by.
"""
import asyncio
import hashlib
from base64 import b64encode
from ipaddress import ip_address
from itertools import cycle
from operator import xor
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

from .client.codec import TABLE, U32, ProtocolError
from .settings import MAX_FRAME

TYPES = {".css": "text/css", ".html": "text/html; charset=utf-8", ".js": "text/javascript",
         ".txt": "text/plain; charset=utf-8", ".woff2": "font/woff2", ".svg": "image/svg+xml"}
PATIENCE = 60                               # seconds for the next request of a connection
CLOSE = 8                                   # the kind of frame that ends a WebSocket


class Door:
    def __init__(self, folder: Path, services: dict[int, Callable]):
        self.folder, self.services = folder.resolve(), services

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """One request after the other, until one makes a WebSocket of the connection."""
        while True:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), PATIENCE)
                request, *lines = head.decode("latin-1").split("\r\n")
                method, target, _ = request.split(" ")
            except (ValueError, asyncio.LimitOverrunError):
                raise ProtocolError("not HTTP") from None
            path = unquote(target.partition("?")[0]).lstrip("/")
            headers = {name.lower(): value.strip()
                       for name, _, value in (line.partition(":") for line in lines)}
            if "sec-websocket-key" in headers:
                return await self.open_socket(path, headers, reader, writer)
            await self.send_file(path, headers.get("if-none-match"), method != "HEAD", writer)

    async def send_file(self, path: str, known: str | None, wanted: bool, writer) -> None:
        file = (self.folder / (path or "index.html")).resolve()
        if path == TABLE.name:
            file = TABLE
        elif not file.is_relative_to(self.folder) or not file.is_file():
            answer(writer, "404 Not Found", Content_Length=0)
            return
        about = file.stat()
        version = f'"{about.st_mtime_ns}"'
        if version == known:
            answer(writer, "304 Not Modified", ETag=version)
            return
        answer(writer, "200 OK", ETag=version, Cache_Control="no-cache",    # ask, then use it
               Content_Type=TYPES.get(file.suffix, "application/octet-stream"),
               Content_Length=about.st_size)
        with file.open("rb") as content:
            while wanted and (part := content.read(1 << 16)):
                writer.write(part)
                await writer.drain()

    async def open_socket(self, path: str, headers: dict[str, str], reader, writer) -> None:
        if not path.isdecimal() or int(path) not in self.services:
            answer(writer, "404 Not Found", Content_Length=0)
            return
        if urlsplit(headers.get("origin", "")).netloc not in ("", headers.get("host")):
            answer(writer, "403 Forbidden", Content_Length=0)       # a page of another site
            return
        address = writer.get_extra_info("peername")[0]
        if ip_address(address).is_loopback:     # a web server on this computer says for whom
            address = headers.get("x-forwarded-for", address).split(",")[-1].strip()
        key = headers["sec-websocket-key"]
        proof = hashlib.sha1(f"{key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11".encode()).digest()
        answer(writer, "101 Switching Protocols", Upgrade="websocket", Connection="Upgrade",
               Sec_WebSocket_Accept=b64encode(proof).decode())
        bytes_of_frames = asyncio.StreamReader()
        unpacking = asyncio.create_task(unpack(reader, bytes_of_frames))
        try:
            await self.services[int(path)](bytes_of_frames, Frames(writer, address))
        finally:
            unpacking.cancel()


async def forward(host: str, port: int, reader: asyncio.StreamReader, writer) -> None:
    """The service of another channel, which is a process of its own."""
    answers, requests = await asyncio.open_connection(host, port)

    async def answer_all() -> None:
        try:
            while True:
                size = await answers.readexactly(U32.size)
                writer.write(size + await answers.readexactly(*U32.unpack(size)))
                await writer.drain()
        except (EOFError, OSError):
            writer.close()                      # which ends the reading below, too

    answering = asyncio.create_task(answer_all())
    try:
        while data := await reader.read(MAX_FRAME):
            requests.write(data)
            await requests.drain()
    finally:
        answering.cancel()
        requests.close()


def answer(writer, status: str, **headers) -> None:
    lines = [f"{name.replace('_', '-')}: {value}\r\n" for name, value in headers.items()]
    writer.write(f"HTTP/1.1 {status}\r\n{''.join(lines)}\r\n".encode())


async def unpack(reader: asyncio.StreamReader, stream: asyncio.StreamReader) -> None:
    """Put the bytes that come in frames into a stream without any."""
    try:
        while True:
            kind, size = await reader.readexactly(2)
            masked, size = size & 128, size & 127
            if size > 125:
                size = int.from_bytes(await reader.readexactly(2 if size == 126 else 8), "big")
            if size > MAX_FRAME:
                raise ProtocolError(f"a WebSocket's frame of {size} bytes")
            mask = await reader.readexactly(4) if masked else bytes(4)
            data = await reader.readexactly(size)
            if kind & 15 == CLOSE:
                stream.feed_eof()
                return
            stream.feed_data(bytes(map(xor, data, cycle(mask))))
    except Exception as error:
        stream.set_exception(error)             # for the service that reads there


class Frames:
    """A StreamWriter that puts what it is given into frames."""

    def __init__(self, writer: asyncio.StreamWriter, address: str = ""):
        self.writer, self.address = writer, address

    def get_extra_info(self, name: str):
        return (self.address, 0) if name == "peername" else self.writer.get_extra_info(name)

    def __getattr__(self, name: str):
        return getattr(self.writer, name)

    def write(self, data: bytes) -> None:
        size = len(data)
        head = (bytes([0x82, size]) if size < 126 else
                b"\x82\x7e" + size.to_bytes(2, "big") if size < 1 << 16 else
                b"\x82\x7f" + size.to_bytes(8, "big"))
        self.writer.write(head + data)
