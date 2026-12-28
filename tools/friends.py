"""Friends and whispers: between the server (tet4server/friends.py) and the game.

The game leaves both to a messenger of Hangame that is gone, but this Tet4.exe takes another one in
its place (docs/PROTOCOL.md, section 12): it tells a window what the player does, and looks into a
file for what is new. Two games of one folder share the files, so their launchers take turns.
"""
import asyncio
import contextlib
import json
import os
import secrets
import ssl
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import AsyncIterator, Callable

from client import ACCOUNTS_PORT, WINDOWS, WINE, machine_code
from pages import web_pages

MARK = b"HSM1"
RECORD = struct.Struct("<I16s64s513s")      # from the game: what, session, name, text
SEEN = 0x63                                 # it has read the file whose number "text" begins with
REQUESTS = {1: "add", 2: "remove", 4: "whisper", 5: "add", 6: "remove"}
ANSWERS = 5, 6                              # to a player who asks to be friends
AGAIN = 15                                  # seconds until a request may come once more: its
                                            # window is still open before


async def attend(game: Path, start: Callable[[str], subprocess.Popen], *login) -> None:
    """Start the game, and stand between it and the server until it ends."""
    messenger, tasks = Messenger(game), []
    mailbox = windows_mailbox() if WINDOWS else wine_mailbox()
    try:
        with contextlib.suppress(OSError, EOFError, asyncio.TimeoutError):  # it can do without
            number = await asyncio.wait_for(anext(mailbox), 60)
            await asyncio.wait_for(messenger.show_window(number), 60)
            tasks = [asyncio.create_task(work) for work in (messenger.hear_game(mailbox),
                                                            messenger.hear_server(*login))]
        async with web_pages(game, lambda name: messenger.tell_server(
                op="guild", name=name)) as addresses:
            process = start(addresses)
            while process.poll() is None:
                await asyncio.sleep(1)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for file in list(messenger.held):
            messenger.give_up(file)


class Messenger:
    def __init__(self, game: Path):
        self.window, self.news = game / "social.runtime.bin", game / "social.response.bin"
        self.session = secrets.token_bytes(16)
        self.held: set[Path] = set()                    # those of the two that are its own now
        self.server: asyncio.StreamWriter | None = None
        self.count, self.seen = 0, asyncio.Event()      # of what the game was told
        self.asking: dict[str, int] = {}                # who asks, and how often before
        self.asked: dict[str, tuple[int, float]] = {}   # the same of all who did, and when last

    async def put(self, file: Path, content: bytes) -> None:
        """Wait until no other launcher has the file there. One that is old was left behind."""
        while file not in self.held:
            with contextlib.suppress(OSError):
                if time.time() - file.stat().st_mtime > 5:
                    file.unlink()
            try:
                with file.open("xb") as new:
                    self.held.add(file)
                    new.write(content)
            except OSError:
                await asyncio.sleep(0.05)

    def give_up(self, file: Path) -> None:
        self.held.discard(file)
        with contextlib.suppress(OSError):
            file.unlink()

    async def show_window(self, number: int) -> None:
        """The game looks for it once, as it enters the lobby."""
        await self.put(self.window, MARK + struct.pack("<I", number) + self.session)

    async def hear_game(self, mailbox: AsyncIterator[bytes]) -> None:
        async for record in mailbox:
            what, session, name, text = RECORD.unpack(record)
            if session != self.session:
                continue
            if what == SEEN and text[:4] == struct.pack("<I", self.count):
                self.seen.set()
            elif what in REQUESTS:
                name, text = (field.split(b"\0")[0].decode("cp949", "replace")
                              for field in (name, text))
                name = name.strip()
                if what not in ANSWERS or name in self.asking:
                    self.tell_server(op=REQUESTS[what], name=name, text=text)

    async def hear_server(self, server: str, secure: bool, name: str, ticket: str) -> None:
        """If the connection breaks there is a new one."""
        await self.tell_game(0, b"")                    # nothing, but it says that it is there
        self.give_up(self.window)
        while True:
            with contextlib.suppress(OSError, asyncio.TimeoutError):
                reader, self.server = await asyncio.open_connection(
                    server, ACCOUNTS_PORT, ssl=ssl.create_default_context() if secure else None)
                with contextlib.closing(self.server):
                    self.tell_server(op="friends", name=name, ticket=ticket)
                    while line := await asyncio.wait_for(reader.readline(), 30):
                        event = json.loads(line.strip() or "{}")
                        if event.get("ok") is False:
                            return
                        if "event" in event:
                            await self.pass_on(**event)
            await asyncio.sleep(5)

    def tell_server(self, **line) -> None:
        if self.server:
            self.server.write(json.dumps(line).encode() + b"\n")

    async def pass_on(self, event: str, name: str, **about) -> None:
        """What the server says. The game ignores a request that it knows, though the player
        only closed its window: one that comes again has to look new, by blanks at its end."""
        if event in ("request", "no request"):
            times, last = self.asked.get(name, (-1, 0))
            if event == "request" and name in self.asking and time.monotonic() < last + AGAIN:
                return
            if name in self.asking:
                about["times"] = self.asking.pop(name)
                await self.tell_game(5, request(name, **about))
            if event == "no request":
                return
            about["times"] = self.asking[name] = (times + 1) % 9
            self.asked[name] = self.asking[name], time.monotonic()
        kind, layout = EVENTS[event]
        await self.tell_game(kind, layout(name, **about))

    async def tell_game(self, kind: int, record: bytes) -> None:
        """Through the file, again and again until the game has read it."""
        self.count += 1
        self.seen.clear()
        while not self.seen.is_set():
            if self.window in self.held:
                os.utime(self.window)                   # not old: the game is still starting
            await self.put(self.news, MARK + self.session + struct.pack(
                "<3I", self.count, kind, len(record)) + record)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.seen.wait(), 0.5)
            self.give_up(self.news)
            if not self.seen.is_set():
                await asyncio.sleep(0.2)                # another launcher's turn


# ---- What the game is told

def friend(name: str, id: int = 0, gender: str = "M", rating: int = 0, channel: int | None = None,
           room: int | None = None, options: str | None = None) -> bytes:
    names, options = name.encode("cp949"), options or ""
    place = {None: "대기실", 0: "싱글"}.get(room, str(room)) if channel else ""
    about = ((options[:1] or "\0") + place).encode("cp949").ljust(6, b"\0") + options[6:7].encode()
    return struct.pack("<21s21s21sxcxxxIcxH31s16sx", str(id).encode(), names, names,
                       gender.encode(), rating, b"1" if channel else b"0",
                       101 if room == 0 else room or 0, b"TET40015A%03d" % (channel or 1), about)


def request(name: str, id: int, gender: str, times: int = 0, **_) -> bytes:
    blanks = b" " * times
    return struct.pack("<21s21s21xcc21x", str(id).encode() + blanks, name.encode("cp949") + blanks,
                       b"0", gender.encode())


def whisper(name: str, text: str) -> bytes:
    return struct.pack("<21x21s42x4096s", name.encode("cp949"), text.encode("cp949", "replace"))


def error(name: str, text: str) -> bytes:
    """The game shows none but as a whisper: from a name that no player can have."""
    return whisper("[Friends]", f"{name} {text}")


EVENTS = {"friend": (1, friend), "no friend": (2, friend), "whisper": (3, whisper),
          "error": (3, error), "request": (4, request), "asked": (6, friend)}


# ---- The window: first its number, and then what the game sends there

async def windows_mailbox() -> AsyncIterator:
    loop, received = asyncio.get_running_loop(), asyncio.Queue()
    threading.Thread(target=receive, daemon=True, args=(
        lambda what: loop.call_soon_threadsafe(received.put_nowait, what),)).start()
    while True:
        yield await received.get()


def receive(put: Callable) -> None:
    """In a thread, which the window belongs to."""
    import ctypes
    from ctypes import wintypes

    class CopyData(ctypes.Structure):
        _fields_ = [("mark", ctypes.c_size_t), ("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    @ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                        ctypes.POINTER(CopyData))
    def take(window, message, sender, data) -> int:
        if message != 0x4A:                 # WM_COPYDATA
            return 0
        put(ctypes.string_at(data.contents.data, data.contents.size))
        return 1

    user32 = ctypes.windll.user32
    user32.CreateWindowExW.restype = wintypes.HWND
    for_messages, procedure = wintypes.HWND(-3), -4
    window = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, for_messages, None, None,
                                    None)
    getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)(wintypes.HWND(window), procedure,
                                                               take)
    put(window)
    while user32.GetMessageW(ctypes.byref(wintypes.MSG()), None, 0, 0) > 0:
        pass


async def wine_mailbox() -> AsyncIterator:
    with tempfile.TemporaryDirectory() as folder:
        program = Path(folder) / "mailbox.exe"
        program.write_bytes(machine_code(Path(__file__).with_name("mailbox.asm")))
        process = await asyncio.create_subprocess_exec(
            "wine", program, env=WINE, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        try:
            yield int.from_bytes(await process.stdout.readexactly(4), "little")
            while True:
                yield await process.stdout.readexactly(RECORD.size)
        finally:
            process.kill()
            await process.wait()
