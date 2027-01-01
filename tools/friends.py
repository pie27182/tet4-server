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
from base64 import b64decode, b64encode
from pathlib import Path
from typing import AsyncIterator, Callable

import watch
from client import ACCOUNTS_PORT, WINDOWS, WINE, machine_code
from pages import web_pages

MARK = b"HSM1"
RECORD = struct.Struct("<II16s64s513s")     # from the game: its process, what, session, name, text
SEEN = 0x63                                 # it has read the file whose number "text" begins with
REQUESTS = {1: "add", 2: "remove", 4: "whisper", 5: "add", 6: "remove"}
ANSWERS = 5, 6                              # to a player who asks to be friends
AGAIN = 15                                  # seconds until a request may come once more: its
                                            # window is still open before
FIELD_PAUSE = 0.065                         # seconds between two looks at the player's field
UNWATCHED_PAUSE = 2                         # and while nobody watches it
STALE = 2                                   # until a game that is watched counts as over


async def attend(game: Path, start: Callable[[str], subprocess.Popen], *login) -> None:
    """Start the game, and stand between it and the server until it ends."""
    messenger, tasks = Messenger(game), []
    mailbox = windows_mailbox() if WINDOWS else wine_mailbox()
    try:
        with contextlib.suppress(OSError, EOFError, asyncio.TimeoutError):  # it can do without
            number = await asyncio.wait_for(anext(mailbox), 60)
            await asyncio.wait_for(messenger.show_window(number), 60)
            tasks = [asyncio.create_task(work) for work in (
                messenger.hear_game(mailbox), messenger.hear_server(*login), messenger.watch())]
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
        watch.hide(game, messenger.process)


class Messenger:
    def __init__(self, game: Path):
        self.folder, self.process = game, 0             # the game's, by its own count
        self.window, self.news = game / "social.runtime.bin", game / "social.response.bin"
        self.session = secrets.token_bytes(16)
        self.held: set[Path] = set()                    # those of the two that are its own now
        self.server: asyncio.StreamWriter | None = None
        self.count, self.seen = 0, asyncio.Event()      # of what the game was told
        self.asking: dict[str, int] = {}                # who asks, and how often before
        self.asked: dict[str, tuple[int, float]] = {}   # the same of all who did, and when last
        self.unwatched = 0.0                            # until then nobody wants the field
        self.game: dict = {}                            # the one that the player sits out,
        self.fields: dict[int, bytes] = {}              # the fields in it, by seat,
        self.heard = 0.0                                # and when the last one came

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
            process, what, session, name, text = RECORD.unpack(record)
            if session != self.session:
                continue
            self.process = process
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
                    self.tell_server(op="field")            # this launcher can show them
                    while line := await asyncio.wait_for(reader.readline(), 30):
                        event = json.loads(line.strip() or "{}")
                        if event.get("ok") is False:
                            return
                        if "name" not in event:
                            self.hear_of_game(**event)
                        elif "event" in event:
                            await self.pass_on(**event)
            await asyncio.sleep(5)

    def tell_server(self, **line) -> None:
        if self.server:
            self.server.write(json.dumps(line).encode() + b"\n")

    def hear_of_game(self, event: str = "", **about) -> None:
        match event:
            case "unwatched":
                self.unwatched = time.monotonic() + UNWATCHED_PAUSE
            case "game":
                if about["game"] != self.game.get("game"):
                    self.fields = {}
                self.game = about
            case "field":
                self.fields[about["seat"]] = b64decode(about["field"])
                self.heard = time.monotonic()

    async def watch(self) -> None:
        """Tell the server the player's field as long as somebody watches it, and show the player
        the others' in a game that it sits out."""
        told = shown = None
        while True:
            await asyncio.sleep(FIELD_PAUSE)
            now = time.monotonic()
            if now >= self.unwatched and self.server and not (
                    self.server.transport.get_write_buffer_size()):
                field = watch.own_field(self.folder, self.process)
                if field and field != told:
                    self.tell_server(op="field", field=b64encode(field).decode())
                    told = field
            # Once the game shows any of them it hides the small fields that it has by itself: so
            # all must be there, and they are not if somebody plays without such a launcher.
            if (now < self.heard + STALE and all(player["out"] or player["seat"] in self.fields
                                                 for player in self.game["players"])):
                watch.show(self.folder, self.process, self.game, self.fields)
                shown = True
            elif shown:
                watch.hide(self.folder, self.process)
                shown = False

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
    about = ((options[:1] or "\0") + place).encode("cp949")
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
        put(struct.pack("<I", sender)       # the game puts its process where a window belongs
            + ctypes.string_at(data.contents.data, data.contents.size))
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
