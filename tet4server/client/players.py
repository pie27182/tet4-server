"""Players with this client: the sockets to reach them by, and the news for all of them."""
import logging
import time
from dataclasses import dataclass

from ..rules.lobby import Lobby, Player, Room
from ..settings import CHANNEL_PORT, REPORT_PAUSE
from . import views
from .codec import Message, pack
from .connection import Connection, broadcast

FAILED = "v2e"                  # the result of a reply that refuses; "" is success

log = logging.getLogger("tet4")


def ports(number: int) -> tuple[int, int]:
    """Of a channel: its channel socket (the lobby) and its game socket (the rooms)."""
    port = CHANNEL_PORT + 2 * (number - 1)
    return port, port + 1


class ClientLobby(Lobby):
    def __init__(self, number: int, database, host: str):
        super().__init__(number, database)
        self.game_socket = dict(game_host=host, game_port=ports(number)[1])
        self.newcomers: list[Connection] = []       # who has not got the shop's goods yet
        self.notice = max(database.notices(0), default=0)   # the last that was shown
        self.last_grant = database.last_grant()

    def tell(self, *batch: Message, but: Player | None = None) -> None:
        broadcast([player.channel for player in self.players.values() if player is not but], *batch)

    def show(self, room: Room) -> None:
        """A room as it is now, in everyone's list. The client lets nobody into one for friends,
        so the host's friends see it as an open one."""
        if not room.number:
            return
        self.tell(pack("Channel_RoomInfoToC", info=views.room(room)))
        if room.friends_only:
            friends = {row["name"] for row in self.database.friends(room.host.account)
                       if row["event"] == "friend"}
            info = views.room(room)
            info["options"] = info["options"].replace("F", "N")
            broadcast([player.channel for player in self.players.values()
                       if player.name in friends], pack("Channel_RoomInfoToC", info=info))

    def close(self, room: Room) -> None:
        if self.rooms.pop(room.number, None):
            self.tell(pack("Channel_RoomInfoToC", info=dict(room=room.number)))


@dataclass(eq=False, kw_only=True)
class Client(Player):
    lobby: ClientLobby
    channel: Connection
    guild: str                              # as the client knows it: it learns no other one
    game: Connection | None = None          # while it is in a room
    launcher_piece_bag: bool = False
    shared_piece_bag: bool = False
    solo_options: str = ""                  # what the Single Mode button asked for
    unseen: bool = False                    # those not in its match have not got its field yet
    reported: float = 0                     # when it last reported somebody


def tell_room(room: Room, *batch: Message, but: Player | None = None) -> None:
    broadcast([player.game for player in room.players if player is not but], *batch)


def report(player: Client, request) -> None:
    """A report (신고) of another player, with the chat that the reporter saw, for the
    operators. The client thanks for it by itself."""
    if time.time() < player.reported + REPORT_PAUSE:
        return
    player.reported = time.time()
    log.info("%s reports %r: %r", player.name, request.reported, request.reason)
    player.lobby.database.report(
        player.lobby.number, player.name, request.reported, request.reason,
        [[line.time, line.member, line.text] for line in request.chat[-50:]])
