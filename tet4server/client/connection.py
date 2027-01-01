"""A client's channel socket or game socket: shares for the cipher, then encrypted frames.

A frame has the mark "XLBP" and a batch: up to four messages with the same ID, each in the slot
of its layer. An empty slot before a filled one holds a marker, and those after the last are
left out. So two messages of one layer never share a batch.
"""
import asyncio
import logging
import secrets
from typing import Callable, Iterable

from ..settings import MAX_BACKLOG, MAX_FRAME
from .cipher import SHARE, Stream, encrypt_all, streams
from .codec import LAYOUTS, U32, Message, ProtocolError

MAGIC = b"XLBP"
EMPTY_SLOT = LAYOUTS["LayerAlignment"].id

log = logging.getLogger("tet4")


async def read_frame(reader: asyncio.StreamReader, decrypt: Callable = bytes) -> bytes:
    """A u32 length and as many bytes."""
    size, = U32.unpack(decrypt(await reader.readexactly(4)))
    if not 4 <= size <= MAX_FRAME:
        raise ProtocolError(f"a frame of {size} bytes")
    return decrypt(await reader.readexactly(size))


class Connection:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer
        self.address = writer.get_extra_info("peername")[0]
        self.name = self.address                # in the log
        self.received: Stream | None = None     # what the client encrypts with
        self.sent: Stream | None = None         # and what the server does; None: neither does

    async def exchange_shares(self, delay: float = 0) -> None:
        """The client's share comes first. Before it there may be a frame that is not encrypted,
        meant for an earlier connection: it would take any answer to that for the share.
        A share of zeros is a browser's, for which HTTPS encrypts: this does not then."""
        share = await self.reader.readexactly(8)
        if share[4:] == MAGIC:
            size, = U32.unpack(share[:4])
            await self.reader.readexactly(min(size, MAX_FRAME) - 4)
            share = await self.reader.readexactly(8)
        share += await self.reader.readexactly(SHARE - 8)
        if not any(share):
            return
        await asyncio.sleep(delay)
        own = secrets.token_bytes(SHARE)
        self.writer.write(own)
        self.received, self.sent = streams(share, own)

    async def receive(self) -> Message | None:
        """The client's next message; None once it has gone."""
        try:
            frame = await read_frame(self.reader, self.received.decrypt if self.received else bytes)
        except (asyncio.IncompleteReadError, ConnectionError):
            return None
        if frame[:4] != MAGIC:
            raise ProtocolError("a frame without its mark")
        slots = 1
        while frame[4 * slots:4 * slots + 4] == EMPTY_SLOT:
            slots += 1
        message = Message(slots - 1, frame[4 * slots:])
        log.debug("%s <- %s", self.name, message)
        return message

    def send(self, *batch: Message) -> None:
        broadcast([self], *batch)

    def close(self) -> None:
        self.writer.close()


def broadcast(connections: Iterable[Connection], *batch: Message) -> None:
    """Send a batch to many. This never waits: a client that has too much unread is cut off."""
    connections = [each for each in connections if not each.writer.is_closing()]
    if not connections:
        return
    slots = [EMPTY_SLOT] * (max(message.layer for message in batch) + 1)
    for message in batch:
        slots[message.layer] = message.body
    frame = MAGIC + b"".join(slots)
    frame = U32.pack(len(frame)) + frame
    secret = [each for each in connections if each.sent]
    sealed = encrypt_all([each.sent for each in secret], frame) if secret else []
    frames = dict(zip(secret, sealed))
    for connection in connections:
        connection.writer.write(frames.get(connection, frame))
        if connection.writer.transport.get_write_buffer_size() > MAX_BACKLOG:
            log.warning("%s does not read: cut off", connection.name)
            connection.writer.transport.abort()
    if log.isEnabledFor(logging.DEBUG):
        log.debug("%s -> %s", ", ".join(each.name for each in connections),
                  " + ".join(map(str, batch)))


class Handlers(dict):
    """Functions by the name of the message that each takes:

        on = Handlers()

        @on("Shop_GetPointInfoToS")
        def points(player, request): ...
    """

    def __call__(self, *names: str):
        def add(function):
            self.update(dict.fromkeys(names, function))
            return function
        return add

    def handle(self, player, message: Message) -> None:
        """Call the function for a message, if any. The client goes on if it fails."""
        if message.name in self:
            try:
                self[message.name](player, message.fields())
            except Exception:
                log.exception("%s: %s", player.name, message.name)
