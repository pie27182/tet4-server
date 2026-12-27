"""The game socket: one room, from entering it to leaving, and its games.

The client connects here when CreateRoomToC, GameJoinRoomToC or the Single Mode reply
names this socket. In a game the clients run everything themselves: the server passes
their in-game messages on to the others in the room, and keeps the score of who is out.
"""
import logging
import math
from functools import partial

from ..config import (CUBE_WON, FAILED, GAME_TP, GOLD_COIN, GOLD_COIN_BONUS, HOST_TP,
                      MAP_PLACES, MIN_GAME_SECONDS, NEXT_PIECES, NO_SUCH_ROOM, PLAYER,
                      PLUS_HOST, PLUS_HOST_BONUS, RATING_TIME, SEND_BOARD, START_AGAIN,
                      SUPER_HOST, SUPER_HOST_BONUS, UNLIMITED_HOLD, WAITING_SEATS, WATCH_ACK,
                      WATCH_REQUEST, WATCH_RESET, WATCHING, WATCHING_SEATS)
from ..domain.game import Play
from ..domain.lobby import Lobby
from ..domain.missions import MISSIONS, accomplished
from ..domain.rating import Result, change, finish
from ..domain.records import GameReport
from ..domain.room import Member, Room
from ..domain.shop import Wallet
from ..protocol.codec import Message, pack, unpack
from ..protocol.dispatch import Connection, on
from ..protocol.session import Session
from . import views

log = logging.getLogger("tet4.game")

# In-game messages a client sends for its room: everyone in it takes each of them at layer
# 3, under the same ID, so they pass on unchanged. The sender gets its own back like the
# rest: it goes by some of them only then (a finished race, switched fields, its own
# lines among the events) and skips the others itself.
RELAYED = (
    "Room_OrderTypeAbnormalEndTetris", "Room_OrderTypeAdjustStableTetris",
    "Room_OrderTypeBasicDataTetris", "Room_OrderTypeChangeTeamTetris",
    "Room_OrderTypeCheckBombTetris", "Room_OrderTypeCheckCollapseTetris",
    "Room_OrderTypeComboTetris", "Room_OrderTypeGameEndOkTetris",
    "Room_OrderTypeGameStartOkTetris", "Room_OrderTypeGageInfoTetris",
    "Room_OrderTypeGarbageSendTetris", "Room_OrderTypeIAmClearTetris",
    "Room_OrderTypeIMSITetris", "Room_OrderTypeItemApplyTetris",
    "Room_OrderTypeItemGetTetris", "Room_OrderTypeItemReflectTetris",
    "Room_OrderTypeItemRemoveTetris", "Room_OrderTypeItemSendTetris",
    "Room_OrderTypeItemStealTetris", "Room_OrderTypeItemStoleTetris",
    "Room_OrderTypeItemStolenTetris", "Room_OrderTypeItemUseTetris",
    "Room_OrderTypeLineUpTetris", "Room_OrderTypeMapSetSyncTetris",
    "Room_OrderTypeMapUpdateTetris", "Room_OrderTypeRankOfMeTetris",
    "Room_OrderTypeRequestBanishMemberTetris",
    "Room_OrderTypeResponseBanishMemberTetris", "Room_OrderTypeRoomInfoTetris",
    "Room_OrderTypeRoomOptionRelay", "Room_OrderTypeSwitchMatrixTetris", "Room_OrderTypeSwitchResultTetris",
    "Room_OrderTypeTeamSetAutoTetris", "Room_OrderTypeTon10Tetris",
    "Room_OrderTypeTriTetTetris", "RoomOrderTypeSetSkipCountTetris",
    "RoomOrderTypeShadowEndTetris", "RoomOrderTypeShadowTimeoverTetris",
)


def seated(lobby: Lobby, room: Room, member: Member) -> Message:
    """A member in its seat, for a member's game: the client seats the player with its
    record and, for its own player, keeps the counts it reads on leaving the room. It
    counts the room's players by their role, to vote on sending one away among others."""
    record = lobby.shop.wallet(member.member_id).record
    return pack("Room_AddMemberToC", views.record_fields(record), host=room.host, role=PLAYER,
                seat=member.seat, member=member.member_id, k7e=member.member_id, k11e=b"M")


def watch(kind: int, seat: int = 0, value: int = 0, sequence: int = 0) -> Message:
    """Watch mode news (config.WATCHING and the rest)."""
    return pack("Room_OrderTypeSetSpeedLevelTetris", kind=kind, seat=seat, value=value,
                sequence=sequence)


def gone(room: Room, member: Member) -> Message:
    """A member left; told so itself, the client returns to the lobby."""
    return pack("Room_DeleteMemberToC", host=room.host, seat=member.seat, member=member.member_id)


class GameConnection(Connection):
    def __init__(self, session: Session, lobby: Lobby):
        super().__init__(session)
        self.lobby = lobby
        self.member_id: bytes | None = None
        self.room: Room | None = None
        self.map_name = b""     # the map this client last showed the room

    async def run(self) -> None:
        try:
            await self.serve()
        finally:
            self.leave_room(tell_self=False)

    def _show(self, room: Room) -> None:
        """Tell the channel about a room's new state; Single Mode rooms are unlisted."""
        if not room.single:
            self.lobby.post(views.room_news(room))

    # --- entering and leaving ------------------------------------------------------------

    @on("Room_EnterRoomToS")
    async def enter_room(self, request: dict) -> None:
        member_id = request["member"]
        # The game socket carries no ticket: with accounts, the member must be logged in
        # on a channel connection from the same address.
        if self.lobby.requires_login and not self.lobby.online_from(member_id, self.session.host):
            raise ConnectionRefusedError(f"{member_id!r} is not logged in from {self.session.host}")
        room = self.lobby.rooms.get(request["room"])
        if (room is None or room.member(member_id) or member_id in room.banished
                or (member := room.add(member_id, self)) is None):
            log.info("%r cannot enter room %d", member_id, request["room"])
            await self.session.send(pack("Room_EnterRoomToC", failcode=NO_SUCH_ROOM,
                                         result=FAILED))
            raise ConnectionRefusedError(f"room {request['room']} refused {member_id!r}")
        self.member_id, self.room = member_id, room
        player = self.lobby.players.get(member_id)
        if player:
            player.room = room
            player.session.post(views.daily_info(self.lobby, member_id))
        log.info("%r entered room %d, seat %d", member_id, room.number, member.seat)
        await self.session.send(pack("Room_EnterRoomToC"))
        self.session.post(watch(WATCH_RESET))   # the client keeps it from its last room
        # Everyone in the room, the newcomer included, seated in the newcomer's game; the
        # others seat the newcomer.
        for other in room.members:
            self.session.post(seated(self.lobby, room, other))
        room.post(seated(self.lobby, room, member), exclude=self)
        if room.watching:
            self._show_watchers(room)
        self._show(room)

    @on("Room_ExitRoomToS")
    async def exit_room(self, request: dict) -> None:
        # The exit button: the client leaves once told that its player left the room.
        self.leave_room(tell_self=True)

    def leave_room(self, tell_self: bool) -> None:
        room, self.room = self.room, None
        if room is None:
            return
        member = room.remove(self)
        if member is None:
            return
        log.info("%r left room %d", member.member_id, room.number)
        if room.game and room.game.player_out(member.member_id, None):
            self.lobby.spawn(self.end_game(room))
        if tell_self:
            self.session.post(gone(room, member))
        room.post(gone(room, member))
        if member.watching:
            self._show_watchers(room)
        player = self.lobby.players.get(member.member_id)
        if player and player.room is room:
            player.room = None
        if room.members:
            self._show(room)
        elif self.lobby.close_room(room):
            self._free(room)

    def _free(self, room: Room) -> None:
        """A closed room's slot is empty again in the room list: in everyone's, or for a
        Single Mode room in its player's, the only list it was in."""
        news = views.free_slot(room.number)
        if not room.single:
            self.lobby.post(news)
        elif player := self.lobby.players.get(room.creator):
            player.session.post(news)

    @on("Room_ReqBanishMemberToS")
    async def banish(self, request: dict) -> None:
        """The host sends a member away (강퇴): the member is told, leaves as with the exit
        button, and cannot come back to this room."""
        target, room = request["member"], self.room
        if room is None or room.host != self.member_id or target == self.member_id:
            return
        member = room.member(target)
        if member is None:
            return
        log.info("room %d: %r sent %r away", room.number, self.member_id, target)
        room.banished.add(target)
        member.connection.session.post(pack("Room_ReqBanishMemberToC", member=target))
        member.connection.leave_room(tell_self=True)

    # --- the room ------------------------------------------------------------------------

    @on("Room_AlterRoomToS")
    async def alter_room(self, request: dict) -> None:
        """The host changes the room's title, password or options (the map is the second
        character of the options): the members' rooms and the room list update."""
        room = self.room
        if room is None or room.single or room.host != self.member_id:
            return              # Single Mode sends an empty one before every game
        s = room.settings
        s.title, s.password = request["title"], request["password"]
        s.options = request["options"] or s.options
        room.post(pack("Room_GetRoomInfoToC", info=views.room_info(room)))
        self._show(room)

    @on("Room_OrderTypeMapSetTetris", raw=True)
    async def map_preview(self, message: Message) -> None:
        """The host's map, name and cells, which the others show on their waiting boards.
        The MapSetTetrisToS right after it gives only the map's place in the list: its
        name is learned here."""
        if self.room is not None:
            self.map_name = unpack("Room_OrderTypeMapSetTetris", message.body)["name"][:64]
            self.room.post(message)

    @on("Room_OrderTypeMapSetTetrisToS")
    async def map_set(self, request: dict) -> None:
        """The host's map choice, for the other members' games, which load the map by name
        or, with `random` 1-3, pick a random map of that kind. An empty name would clear
        the map the preview just showed, so a map whose name is not known is not sent
        (a game itself always starts on the host's map: LetsGameStart carries it)."""
        room = self.room
        if room is None:
            return
        place, random = request["place"], request["random"]
        if self.map_name and not random and place < MAP_PLACES:
            self.lobby.map_names[(room.mode, place)] = self.map_name
        self.map_name = b""     # a choice sent alone (for a newcomer) is looked up
        name = self.lobby.map_names.get((room.mode, place), b"")
        if name or random:
            room.post(pack("Room_OrderTypeMapSetTetrisToC", seat=request["seat"], name=name,
                           random=random, unknown1=request["unknown1"],
                           unknown2=request["unknown2"]))

    @on("Chatting_ChatStringToS")
    async def chat(self, request: dict) -> None:
        if self.room is not None:
            self.room.post(pack("Chatting_ChatStringToC", request, member=self.member_id))

    @on("Room_ComplaintSvcKorToS")
    async def report(self, request: dict) -> None:
        """The room's report button (신고), as in the lobby."""
        if self.room is not None:
            self.lobby.report(self.member_id, request)

    @on(*RELAYED, raw=True)
    async def relay(self, message: Message) -> None:
        """Pass an in-game message on to everyone in the room, unchanged."""
        if self.room is not None:
            self.room.post(message)

    @on("Room_OrderTypeSetSpeedLevelTetris", raw=True)
    async def speed_level(self, message: Message) -> None:
        """The room's speed level, for everyone in it; or the watch mode button (관전
        모드), with which a member sits the next games out or plays again. The client
        repeats that request until it is acknowledged."""
        request = unpack("Room_OrderTypeSetSpeedLevelTetris", message.body)
        if self.room is None:
            return
        if request["kind"] != WATCH_REQUEST:
            self.room.post(message)
            return
        member = self.room.member(self.member_id)
        member.watching = bool(request["value"])
        self.session.post(watch(WATCH_ACK, sequence=request["sequence"]))
        self.session.post(watch(WATCHING, value=member.watching))
        self._show_watchers(self.room)

    @staticmethod
    def _show_watchers(room: Room) -> None:
        """Mark the seats that watch and those waiting for the next game, two masks, on
        everyone's boards: the client draws both marks on the second message."""
        room.post(watch(WATCHING_SEATS, seat=room.watching))
        room.post(watch(WAITING_SEATS, seat=room.waiting, value=room.game is not None))

    # --- games ---------------------------------------------------------------------------

    @on("Room_OrderTypePolyMinoPutTetris", "Room_OrderTypePolyMinoPutPieceTetris", raw=True)
    async def piece(self, message: Message) -> None:
        """A piece put down, for everyone in the room. A member outside the game starts no
        boards, and draws pieces only on one it was sent: on a player's first piece, when
        it is sure to play, its client is asked to send its board to such members."""
        room = self.room
        if room is None:
            return
        room.post(message)
        game = room.game
        if game and self.member_id in game.unseen:
            game.unseen.remove(self.member_id)
            own = room.member(self.member_id).seat
            for member in room.members:
                if member.member_id not in game.teams:
                    self.session.post(watch(SEND_BOARD, seat=own, value=member.seat))

    @on("Room_GaeaGameValueSvcKorToS")
    async def won(self, request: dict) -> None:
        """A Happy Cube won, at most one a game: the player's client shows it itself, and
        the lobby lets the player open it."""
        game = self.room and self.room.game
        if game and self.member_id not in game.cubes and any(
                value["name"] == CUBE_WON for value in request["values"]):
            game.cubes.add(self.member_id)
            await self.lobby.shop.win_cube(self.member_id)

    @on("Room_StartNewGameToS")
    async def start_new_game(self, request: dict) -> None:
        """A Single Mode game starts, with the player's items for it."""
        if self.room is not None and self.room.single:
            self.room.post(*self._items(self.room))

    def _items(self, room: Room) -> tuple[Message, Message]:
        """StartNewGameToC with each member's items for the game: unlimited hold lifts
        the hold limit, and next shows more of the coming pieces."""
        owns = self.lobby.shop.owns
        return pack("Room_StartNewGameToC"), pack(
            "Room_OrderTypeStartNewGameTetrisToC",
            items=[dict(member=m.member_id, hold=owns(m.member_id, UNLIMITED_HOLD),
                        next=owns(m.member_id, NEXT_PIECES)) for m in room.members])

    @on("Room_OrderTypeLetsGameStartTetris")
    async def lets_game_start(self, request: dict) -> None:
        """The host starts a multiplayer game: every member, the host included, starts it
        on LetsGameStartOk, with the same seats, teams and map; the client never sends that
        message itself. The host's client names everyone in the room: a member in watch
        mode is taken out here, and without two sides left the host may try again."""
        room = self.room
        if room is None or room.host != self.member_id or room.game:
            return
        request.pop("kind")
        if request["map"] and request["place"] < MAP_PLACES:
            self.lobby.map_names[(room.mode, request["place"])] = request["map"][:64]
        game = room.start_game(dict(zip(request["players"], request["teams"])))
        if game is None:
            self.session.post(watch(START_AGAIN))
            return
        request["players"] = [player if player in game.teams else b""
                              for player in request["players"]]
        game.records = {m: self.lobby.shop.wallet(m).record for m in game.teams}
        room.post(*self._items(room))
        room.post(pack("Room_OrderTypeLetsGameStartOkTetris", request))
        self._show(room)

    @on("Room_OrderTypeIWillDieTetris", raw=True)
    async def out(self, message: Message) -> None:
        """A player is out: topped out, or the last one in once the others are, or in a
        race or a painting because somebody finished. When every player has reported, the
        game ends."""
        room = self.room
        if room is None:
            return
        room.post(message)
        play = Play.reported(unpack("Room_OrderTypeIWillDieTetris", message.body))
        if room.game and room.game.player_out(self.member_id, play):
            await self.end_game(room)

    async def end_game(self, room: Room) -> None:
        """A game is over. Its results are kept first; then the game report gives the
        clients the players' new records, from which the result board after it draws the
        player's progress and a new grade; the board closes five seconds later. A game is
        void, without TP, 내공, wins and losses, with one player or in no time."""
        game, room.game = room.game, None
        places, shop, host = game.places(), self.lobby.shop, room.host
        log.info("room %d: game over, %s", room.number,
                 ", ".join(f"{place}. {member!r}" for place, member in places))
        void = len(places) < 2 or game.seconds < MIN_GAME_SECONDS
        sides: dict[int, list[int]] = {}        # the 내공 of the players at each place
        for place, member in places:
            sides.setdefault(place, []).append(game.records[member].rating)
        reports, daily, scores, news = [], [], [], []
        for place, member in places:
            wallet, record, play = shop.wallet(member), game.records[member], game.out[member]
            if void:
                result = Result(record, record)
            else:
                gain = change(record.rating, place, sides, left=play is None)
                bonus, tp = 0, 0
                if play is not None:
                    behind = sum(its > place for its, _ in places)
                    gain, bonus, tp = self._bonuses(wallet, member == host, gain, behind)
                result, before, after = await shop.finish_game(member, partial(
                    finish, won=place == 1, gain=gain, bonus=bonus, tp=tp, play=play,
                    measured=game.measures(play)))
                news.append((member, views.points_changed(before, after),
                             views.refresh(member, result.after)))
                if seated := room.member(member):
                    for number in accomplished(result.before, result.after):
                        seated.connection.session.post(
                            pack("Room_OrderTypeMissionCompleteTetrisToC", mission=number,
                                 text=MISSIONS[number].text))
            scores.append(views.score_report(member, result.after))
            daily.append(views.daily(self.lobby, member))
            reports.append(views.game_report(member, place, game.teams[member], result,
                                             play or Play(), wallet, void))
        if void:        # the board says so, with each report's own mark
            room.post(pack("Room_OrderTypeGameInfoToC", judged=1, counts=0))
        room.post(pack("Room_GameReportToC", members=scores),
                  pack("Room_OrderTypeGameReportTetrisToC", room=room.number, reports=daily))
        room.post(pack("Room_OrderTypeLetsGameEndTetrisToC", reports=reports))
        if any(member.member_id not in game.teams for member in room.members):
            self._show_watchers(room)       # nobody waits any more
        if room.members:
            self._show(room)
        for member, balance, row in news:
            if player := self.lobby.players.get(member):
                player.session.post(balance)
            self.lobby.post(row)

    @staticmethod
    def _bonuses(wallet: Wallet, host: bool, gain: int, behind: int) -> tuple[int, int, int]:
        """The 내공 for a game with the player's items, the bonus on it and the TP: a host
        with plus or super room host wins more of both, 내공 time doubles the 내공 won (but
        not the bonus, for which the board has two digits), and the gold coin emblem
        brings more TP."""
        items, tp = wallet.items, GAME_TP * (1 + behind)
        percent = (0 if not host else SUPER_HOST_BONUS if SUPER_HOST in items
                   else PLUS_HOST_BONUS if PLUS_HOST in items else 0)
        if percent:
            tp += HOST_TP
        if wallet.emblem == GOLD_COIN:
            tp = math.ceil(tp * (100 + GOLD_COIN_BONUS) / 100)
        bonus = max(gain, 0) * percent // 100
        if gain > 0 and any(item in items for item in RATING_TIME):
            gain *= 2
        return gain, bonus, tp

    @on("Room_OrderTypeSingleModeGameReportTetrisToS")
    async def single_mode_report(self, request: dict) -> None:
        """A Single Mode game is over: the reply carries the mode's new standing, which
        the result screen shows, this game's result first."""
        if request["member"] != self.member_id:
            log.warning("%s: report for %r ignored", self.session.peer, request["member"])
            return
        report = GameReport(self.member_id, request["mode"], request["value"],
                            bool(request["completed"]))
        standing = await self.lobby.records.add_game(report)
        result = report.value if report.completed else 0
        await self.session.send(pack(
            "Room_OrderTypeSingleModeGameReportTetrisToC", member=self.member_id,
            report=dict(member=self.member_id),
            standing=views.single_mode(report.mode, standing, result)))
