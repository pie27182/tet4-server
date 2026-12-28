"""Friends and whispers (친구, 귓말). The client leaves them to a messenger, for which the launcher
stands in: a connection to it stays open while its player plays, with lines of JSON both ways.

    {"op": "add", "name": "bob"}                        ask, or agree to being asked
    {"op": "remove", "name": "bob"}                     a friend, or a request
    {"op": "whisper", "name": "bob", "text": "hi"}

    {"event": "friend", "id": 7, "name": "bob", "gender": "M", "rating": 1200,
     "channel": 1, "room": 3, "options": "Y000MNN"}     no channel: offline; no room: in the lobby
    {"event": "request", ...}                           bob asks; the same as of a friend
    {"event": "no friend", ...}                         not any more; and "no request"
    {"event": "asked", "name": "bob"}                   the request is on its way
    {"event": "whisper", "name": "bob", "text": "hi"}
    {"event": "error", "name": "bob", "text": "..."}    what is wrong with the last line

All launchers connect to the first channel's process, whichever channel their players are in.
"""
import asyncio
import json
import logging

from .database import Database
from .settings import MAX_BACKLOG, MAX_FRIENDS, ROLL_CALL, WHISPER_LENGTH

log = logging.getLogger("tet4")


class Line:
    """The connection to a launcher."""

    def __init__(self, writer: asyncio.StreamWriter):
        self.writer = writer
        self.known: dict[int, dict] = {}        # what it was told of friends and requests, by id

    def send(self, **event) -> None:
        self.writer.write(json.dumps(event).encode() + b"\n")
        if self.writer.transport.get_write_buffer_size() > MAX_BACKLOG:
            self.writer.transport.abort()


class Friends:
    def __init__(self, database: Database):
        self.database = database
        self.lines: dict[str, Line] = {}        # by account

    async def serve(self, account: str, reader: asyncio.StreamReader, writer) -> None:
        line = self.lines[account] = Line(writer)
        try:
            while True:
                self.show(account)
                try:
                    request = await asyncio.wait_for(reader.readline(), ROLL_CALL)
                except asyncio.TimeoutError:
                    writer.write(b"\n")         # or a router between the two forgets them
                    continue
                if not request:
                    break
                request = json.loads(request)
                if error := self.answer(account, **request):
                    line.send(event="error", name=request["name"], text=error)
        except (ValueError, TypeError) as error:
            log.info("%s: %s", account, error)
        finally:
            if self.lines.get(account) is line:
                del self.lines[account]

    def show(self, account: str) -> None:
        """Tell a player what is new about the friends."""
        if line := self.lines.get(account):
            now = {row["id"]: row for row in self.database.friends(account)}
            for id, row in line.known.items():
                if id not in now or now[id]["event"] != row["event"]:
                    line.send(**{**row, "event": "no " + row["event"]})
            for id, row in now.items():
                if row != line.known.get(id):
                    line.send(**row)
            line.known = now

    def answer(self, account: str, op: str, name: str, text: str = "") -> str | None:
        """Do what a line says; what is wrong with it, if anything."""
        friend, own_name = self.database.account_of(name), self.database.nickname(account)
        if not friend or not own_name:
            return "is not a player"
        match op:
            case "add":
                known = self.lines[account].known.values()
                if friend == account:
                    return "is you"
                if any(row["name"] == name and row["event"] == "friend" for row in known):
                    return "is your friend already"
                if self.database.asked(account) >= MAX_FRIENDS:
                    return f"cannot be added: you can have up to {MAX_FRIENDS} friends"
                if not self.database.befriend(account, friend):
                    self.lines[account].send(event="asked", name=name)
            case "remove":
                self.database.part(account, friend)
            case "whisper":
                if self.database.room(friend) == 0:
                    return "is in Single Mode, where no whispers arrive"
                if friend not in self.lines:
                    return "cannot get whispers now"
                self.lines[friend].send(event="whisper", name=own_name,
                                        text=text[:WHISPER_LENGTH])
        self.show(friend)
