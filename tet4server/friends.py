"""Friends, whispers and guilds (친구, 귓말, 길드). The client leaves them to a messenger and a web
site, for which the launcher stands in: a connection to it stays open while its player plays, with
lines of JSON both ways.

    {"op": "add", "name": "bob"}                        ask, or agree to being asked
    {"op": "remove", "name": "bob"}                     a friend, or a request
    {"op": "whisper", "name": "bob", "text": "hi"}
    {"op": "guild", "name": "Night Owls"}               be in it from the next login on; "": none
    {"op": "school", "name": "Seoul High", "rank": 3}   the same for the school and the rank in it
    {"op": "field", "field": "SE9D..."}                 the player's field (tools/watch.py); without
                                                        one: this launcher can show those of others

    {"event": "friend", "id": 7, "name": "bob", "gender": "M", "rating": 1200,
     "channel": 1, "room": 3, "options": "Y000MNN"}     no channel: offline; no room: in the lobby
    {"event": "request", ...}                           bob asks; the same as of a friend
    {"event": "no friend", ...}                         not any more; and "no request"
    {"event": "asked", "name": "bob"}                   the request is on its way
    {"event": "whisper", "name": "bob", "text": "hi"}
    {"event": "error", "name": "bob", "text": "..."}    what is wrong with the last line
    {"event": "unwatched"}                              nobody wants the field now
    {"event": "game", "game": 5, "items": true, "players": [{"seat": 0, "name": "bob", ...}]}
                                                        what the player watches (client/views.py)
    {"event": "field", "seat": 0, "field": "SE9D..."}   and a field in it

All launchers connect to the first channel's process, whichever channel their players are in.
"""
import asyncio
import json
import logging
import re

from .database import Database
from .settings import MAX_BACKLOG, MAX_FRIENDS, ROLL_CALL, WHISPER_LENGTH

log = logging.getLogger("tet4")


class Line:
    """The connection to a launcher."""

    def __init__(self, writer: asyncio.StreamWriter):
        self.writer = writer
        self.known: dict[int, dict] = {}        # what it was told of friends and requests, by id
        self.shows_fields = False
        self.game: dict | None = None           # the last that it was told of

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
            request = {}
            while True:
                self.lines.setdefault(account, line)    # after a second login was refused
                if request.get("op") != "field":        # these come fast, and change no friends
                    self.show(account)
                try:
                    request = await asyncio.wait_for(reader.readline(), ROLL_CALL)
                except asyncio.TimeoutError:
                    writer.write(b"\n")         # or a router between the two forgets them
                    request = {}
                    continue
                if not request:
                    break
                request = json.loads(request)
                if request.get("op") == "field":
                    line.shows_fields = True
                    if not self.pass_on(account, request.get("field")):
                        line.send(event="unwatched")
                elif error := self.answer(account, **request):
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

    def pass_on(self, account: str, field: str | None) -> bool:
        """A player's field, to those who sit its game out; False if there are none."""
        game = self.database.game(account) if field else None
        if not game or account not in game["playing"]:
            return False
        viewers = [self.lines[viewer] for viewer in game["viewers"]
                   if viewer in self.lines and self.lines[viewer].shows_fields]
        for line in viewers:
            if line.game != game["shown"]:
                line.game = game["shown"]
                line.send(event="game", **line.game)
            line.send(event="field", seat=game["playing"][account], field=field)
        return bool(viewers)

    def answer(self, account: str, op: str, name: str, text: str = "",
               rank: int = 0) -> str | None:
        """Do what a line says; what is wrong with it, if anything."""
        if op == "guild":
            return self.enter_guild(account, name)
        if op == "school":
            return self.enter_school(account, name, rank)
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
                    if line := self.lines.get(friend):      # and once more, if asked before
                        line.known = {id: row for id, row in line.known.items()
                                      if row["name"] != own_name}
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

    def enter_guild(self, account: str, name: str) -> None:
        """What the client can take of the name: it has 20 bytes for it, and puts it into the
        addresses of pages as it is."""
        name = re.sub(r"[^\w ]", "", name).encode("cp949", "ignore")[:20]
        with self.database.changing(account) as [profile]:
            profile.guild = name.decode("cp949", "ignore").strip()

    def enter_school(self, account: str, name: str, rank: int = 0) -> str | None:
        """The client only shows a player's school and rank in it (0x0047C1D0)."""
        if not isinstance(rank, int) or isinstance(rank, bool) or not 0 <= rank <= 0xFFFFFFFF:
            return "rank: 0 to 4294967295"
        if not isinstance(name, str):
            return "school: a name"
        name = re.sub(r"[^\w ]", "", name).encode("cp949", "ignore")
        with self.database.changing(account) as [profile]:
            profile.school = name.decode("cp949", "ignore").strip()
            profile.school_rank = rank
        return None
