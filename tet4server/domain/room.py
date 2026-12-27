"""A room: its settings, its members in their seats, its host and the game they play."""
from dataclasses import dataclass, field

from ..config import ROOM_EMPTY, ROOM_PLAYING, ROOM_WAITING, SEATS, SINGLE_MODE
from ..protocol.session import broadcast
from .game import Game


@dataclass
class Settings:
    """What the room's creator chose."""
    title: bytes = b""
    password: bytes = b""
    options: bytes = b""     # the mode letter, the map and flags (config.SINGLE_MODE)
    limit: int = 0           # players asked for
    # Fields the client sets and reads back that the server does not interpret.
    echo: dict = field(default_factory=dict)


@dataclass(eq=False)
class Member:
    """A player in a room: its seat and its game connection (anything with a session)."""
    member_id: bytes
    seat: int
    connection: object
    watching: bool = False   # in watch mode (관전 모드): it sits the games out


class Room:
    def __init__(self, number: int, creator: bytes, settings: Settings):
        self.number = number
        self.creator = creator
        self.host = creator
        self.settings = settings
        self.single = settings.options[4:5] == SINGLE_MODE   # private to one player, unlisted
        self.members: list[Member] = []
        self.game: Game | None = None     # the multiplayer game being played
        self.banished: set[bytes] = set()  # members the host sent away, kept out

    @property
    def limit(self) -> int:
        """Players allowed: the creator's choice, within the seats."""
        return 1 if self.single else min(max(self.settings.limit, 2), SEATS)

    @property
    def private(self) -> bool:
        return bool(self.settings.password)

    @property
    def state(self) -> int:
        if not self.members:
            return ROOM_EMPTY
        return ROOM_PLAYING if self.game or len(self.members) >= self.limit else ROOM_WAITING

    @property
    def mode(self) -> bytes:
        """The mode letter of the options: Y item battle, N no items, R race, ..."""
        return self.settings.options[:1]

    def seat_free(self) -> int | None:
        taken = {m.seat for m in self.members}
        return next((s for s in range(self.limit) if s not in taken), None)

    def add(self, member_id: bytes, connection: object) -> Member | None:
        """Seat a player in the first free seat; None when the room is full."""
        seat = self.seat_free()
        if seat is None:
            return None
        member = Member(member_id, seat, connection)
        self.members.append(member)
        self.members.sort(key=lambda m: m.seat)
        return member

    def remove(self, connection: object) -> Member | None:
        """Take a player out; the next member in seat order hosts if the host left."""
        for member in self.members:
            if member.connection is connection:
                self.members.remove(member)
                if member.member_id == self.host and self.members:
                    self.host = self.members[0].member_id
                return member
        return None

    def member(self, member_id: bytes) -> Member | None:
        return next((m for m in self.members if m.member_id == member_id), None)

    def start_game(self, teams: dict[bytes, int]) -> Game | None:
        """Start a game for these players, each with its team (0 for none), as far as they
        are members and do not watch; None when that leaves fewer than two sides."""
        players = {m.member_id: teams[m.member_id] for m in self.members
                   if m.member_id in teams and not m.watching}
        if len({team or player for player, team in players.items()}) < 2:
            return None
        self.game = Game(self.mode, players)
        if len(players) < len(self.members):
            self.game.unseen.update(players)
        return self.game

    @property
    def watching(self) -> int:
        """The seats in watch mode, as a mask."""
        return sum(1 << m.seat for m in self.members if m.watching)

    @property
    def waiting(self) -> int:
        """The seats waiting for the next game, as a mask: neither watching nor playing."""
        return sum(1 << m.seat for m in self.members
                   if self.game and not m.watching and m.member_id not in self.game.teams)

    def post(self, *messages, exclude: object = None) -> None:
        """Send one batch to every member but the connection `exclude`, without waiting."""
        broadcast([member.connection.session for member in self.members
                   if member.connection is not exclude], *messages)
