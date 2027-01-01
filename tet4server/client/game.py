"""The game socket: a room, from entering it to leaving, and its games.

The clients play a game among themselves. The server passes on what they tell each other (the
messages marked "relay" in messages.txt), and keeps who is out.
"""
import logging
from dataclasses import fields
from pathlib import Path
from secrets import randbits

from ..rules.lobby import SEATS, Room
from ..rules.match import Figures, Match, Mode
from ..rules.missions import MISSIONS
from . import views
from .codec import Message, pack
from .connection import Connection, Handlers
from .players import FAILED, Client, ClientLobby, report, tell_room

MODES = {"Y": Mode.ITEMS, "N": Mode.NO_ITEMS, "R": Mode.RACE, "S": Mode.SURVIVAL,
         "H": Mode.PAINTING}            # by the first letter of a room's options
MOST = 4_000_000                        # of a player's figures; more does not fit the messages
SHARED_BAG = "tet4-bag-v1"
BAG_OFFER, BAG_SEED = b"T4Q?", b"T4Q!"
SHARE_DELAY = 0.2       # Single Mode's client connects twice, and must give the first connection
                        # up before that has its share. No other room may take longer than it has
                        # to: until it is open this client uses the one before, which is gone

# Kinds of SetSpeedLevel, the message that serves the watch mode (관전 모드) as well.
(YOU_WATCH, SEND_BOARD, WAITING_SEATS, START_AGAIN, WATCHING_SEATS, NEW_ROOM, WATCH_BUTTON,
 ACKNOWLEDGED) = range(2, 10)

log = logging.getLogger("tet4")
on = Handlers()


async def serve(lobby: ClientLobby, reader, writer) -> None:
    client = Connection(reader, writer)
    alone = any(player.admitted and not player.admitted.number
                and player.channel.address == client.address for player in lobby.players.values())
    await client.exchange_shares(SHARE_DELAY if alone else 0)
    player = await enter(client, lobby)
    if player is None:
        return
    try:
        while message := await client.receive():
            if player.game is not client:       # it has left the room
                continue
            if message.layout and message.layout.relay:
                tell_room(player.room, message)
            on.handle(player, message)
    finally:
        if player.game is client:
            leave(player)


# ---- Entering and leaving

async def enter(client: Connection, lobby: ClientLobby) -> Client | None:
    """This socket brings no ticket: the player must be in the lobby, from the same address, and
    have been let into this room there."""
    message = await client.receive()
    if message is None or message.name != "Room_EnterRoomToS":
        return None
    request = message.fields()
    player = lobby.find(request.member)
    room = player and player.admitted
    if (not room or room.number != request.room or room.full or player.room
            or player.channel.address != client.address
            or room.number and lobby.rooms.setdefault(room.number, room) is not room):
        log.info("%s: %r may not enter room %d", client.name, request.member, request.room)
        client.send(pack("Room_EnterRoomToC", result=FAILED))
        return None
    room.add(player)
    lobby.database.move(player.account, room.number, room.options)
    player.game, client.name = client, player.name
    player.shared_piece_bag = player.launcher_piece_bag or request.k52e == SHARED_BAG
    log.info("%s enters room %d", player.name, room.number)
    player.channel.send(views.day(player))
    client.send(pack("Room_EnterRoomToC"))
    client.send(watch(NEW_ROOM))
    for other in room.players:
        client.send(views.seated(other))
    tell_room(room, views.seated(player), but=player)
    if room.match or any(other.watching for other in room.players):
        show_watchers(room)
    show_game(room)
    if match := room.match:
        for other in room.players:
            if other in match.teams and other not in match.out and not other.unseen:
                other.game.send(watch(SEND_BOARD, seat=other.seat, value=player.seat))
    lobby.show(room)
    return player


def leave(player: Client) -> None:
    """By the exit button, sent away, or cut off."""
    lobby, room, client = player.lobby, player.room, player.game
    room.remove(player)
    lobby.database.move(player.account)
    player.game = None
    log.info("%s leaves room %d", player.name, room.number)
    gone = pack("Room_DeleteMemberToC", host=room.host.name, seat=player.seat, member=player.name)
    client.send(gone)               # and the client closes the socket
    tell_room(room, gone)
    if player.watching:
        show_watchers(room)
    if match := room.match:
        if match.drop(player, None):
            settle(room)
        elif player in match.results:
            show_result(player)
    show_game(room)
    if room.players:
        lobby.show(room)
    else:
        lobby.close(room)


@on("Room_ExitRoomToS")
def exit_room(player: Client, _) -> None:
    leave(player)


@on("Room_ReqBanishMemberToS")
def banish(player: Client, request) -> None:
    """The host sends a member away, for as long as the room is open."""
    room = player.room
    for target in room.players:
        if player is room.host and target is not player and target.name == request.member:
            room.banished.add(target.account)
            target.game.send(pack("Room_ReqBanishMemberToC", member=target.name))
            leave(target)
            break


# ---- The room

@on("Room_AlterRoomToS")
def alter_room(player: Client, request) -> None:
    room = player.room
    if player is not room.host or request.options[:1] not in MODES:     # "" in Single Mode
        return
    room.title, room.password = request.title, request.password
    room.options = request.options[:7]      # without what views.room adds to them
    for member in room.players:
        player.lobby.database.move(member.account, room.number, room.options)
    tell_room(room, pack("Room_GetRoomInfoToC", info=views.room(room)))
    player.lobby.show(room)


@on("Room_OrderTypeMapSetTetrisToS")
def choose_map(player: Client, request) -> None:
    room = player.room
    names = MAPS[room.options[0]]
    if player is not room.host or request.place >= len(names):
        return
    tell_room(room, pack("Room_OrderTypeMapSetTetrisToC", seat=request.seat,
                         name=names[request.place], random=request.random))
    if room.map != request.place:
        room.map = request.place
        player.lobby.show(room)


def _read_maps() -> dict[str, list[str]]:
    """The names of the client's maps, by the first letter of a room's options."""
    maps, names = {}, []
    for line in Path(__file__).with_name("maps.txt").read_text("utf-8").splitlines():
        words = line.partition("#")[0].split()
        if words and not line[0].isspace():
            names = maps[words.pop(0)] = []
        names += words
    return maps


MAPS = _read_maps()


@on("Chatting_ChatStringToS")
def chat(player: Client, request) -> None:
    request.member = player.name
    tell_room(player.room, pack("Chatting_ChatStringToC", **vars(request)))


on("Room_ComplaintSvcKorToS")(report)


@on("Room_OrderTypeSetSpeedLevelTetris")
def speed_level(player: Client, request) -> None:
    """The host's speed level, for everyone; or the watch mode's button."""
    if request.kind != WATCH_BUTTON:
        tell_room(player.room, pack("Room_OrderTypeSetSpeedLevelTetris", **vars(request)))
        return
    player.watching = bool(request.value)
    player.game.send(watch(ACKNOWLEDGED, sequence=request.sequence))
    player.game.send(watch(YOU_WATCH, value=player.watching))
    show_watchers(player.room)


def watch(kind: int, **fields) -> Message:
    return pack("Room_OrderTypeSetSpeedLevelTetris", kind=kind, **fields)


def show_watchers(room: Room) -> None:
    """Mark the seats that watch and those that wait for the next game, on everyone's boards."""
    def mask(players) -> int:
        return sum(1 << player.seat for player in players)

    playing = room.match.teams if room.match else room.players
    tell_room(room, watch(WATCHING_SEATS, seat=mask(each for each in room.players
                                                    if each.watching)))
    tell_room(room, watch(WAITING_SEATS, value=bool(room.match), seat=mask(
        each for each in room.players if each not in playing and not each.watching)))


def show_game(room: Room) -> None:
    """To the launchers of those who sit it out."""
    room.host.lobby.database.show_game(room.host.lobby.number, room.number, views.game(room))


# ---- Games

@on("Room_StartNewGameToS")
def start_solo_game(player: Client, _) -> None:
    player.game.send(*views.items([player]))


@on("Room_OrderTypeSingleModeGameReportTetrisToS")
def end_solo_game(player: Client, request) -> None:
    result = request.value if request.completed else 0
    with player.lobby.changing(player.account) as [profile]:
        profile.solo_game(request.mode, result)
    player.game.send(pack(
        "Room_OrderTypeSingleModeGameReportTetrisToC", member=player.name,
        day=views.game_report(player),
        records=views.single_mode(player.lobby.database, profile, request.mode, result)))


@on("Room_OrderTypeLetsGameStartTetris")
def start_game(player: Client, request) -> None:
    """The host starts a game, and nobody plays before the answer. The host's client names
    everyone in the room; those who watch are left out here."""
    room = player.room
    if player is not room.host or room.match:
        return
    if len(request.players) != SEATS or len(request.teams) != SEATS:
        return
    teams = {each: request.teams[each.seat] for each in room.players
             if not each.watching and request.players[each.seat] == each.name}
    assigned = [team for team in teams.values() if team]
    # Tet4 0x00576fd0 allows mixed solo/team seats only if each team has one member.
    if (any(team > 3 for team in assigned)
            or len({team or each for each, team in teams.items()}) < 2
            or (0 in teams.values() and len(set(assigned)) < len(assigned))):
        # The host's client holds the game for started (0x005781A3: room + 0x28), and would tell
        # those who come so, too. This sets it back, and then the button may show again; it has
        # no effect in one batch with the other.
        player.game.send(pack("Room_OrderTypeRoomInfoTetris", seat=player.seat, _1=0))
        player.game.send(watch(START_AGAIN))
        return
    room.match = Match(MODES[room.options[0]], teams, player)
    names = [""] * SEATS
    for each in teams:
        names[each.seat], each.unseen = each.name, True
    log.info("room %d: a game of %s", room.number, ", ".join(filter(None, names)))
    start = dict(map=request.map, place=request.place, random=request.random,
                 players=names, teams=request.teams)
    cells, shared = game_cells(player, request, teams)
    message = pack("Room_OrderTypeLetsGameStartOkTetris", cells=cells, **start)
    if shared:
        watching = pack("Room_OrderTypeLetsGameStartOkTetris", **start)
        for each in room.players:
            each.game.send(message if each in teams else watching)
    else:
        tell_room(room, message)
    tell_room(room, *views.items(teams))
    player.lobby.show(room)
    show_game(room)


def game_cells(host, request, players):
    """The mapless extension uses an empty vector slot and is never echoed unchecked."""
    cells = request.cells
    tag = bytes(cells[:4]) if len(cells) == 8 else b""
    if tag == BAG_OFFER:
        proposal = int.from_bytes(bytes(cells[4:]), "little")
    elif not cells and host.launcher_piece_bag:
        proposal = 0
    else:
        return ([] if tag == BAG_SEED else cells), False
    if (host.room.options[0] not in "NY" or request.map not in ("", "노맵") or request.place
            or request.random or not host.shared_piece_bag
            or not all(each.shared_piece_bag for each in players)):
        return [], False
    seed = proposal ^ randbits(32)
    return list(BAG_SEED + seed.to_bytes(4, "little")), True


@on("Room_OrderTypePolyMinoPutTetris", "Room_OrderTypePolyMinoPutPieceTetris")
def piece(player: Client, _) -> None:
    """Those who sit the game out see a player's field only once its client has sent it to them:
    it is asked to with its first piece, when it is sure to play."""
    match = player.room.match
    if match and player.unseen:
        player.unseen = False
        for other in player.room.players:
            if other not in match.teams:
                player.game.send(watch(SEND_BOARD, seat=player.seat, value=other.seat))


@on("Room_GaeaGameValueSvcKorToS")
def win_cube(player: Client, request) -> None:
    """At most one a game."""
    match = player.room.match
    if (match and player in match.teams and player not in match.cubes
            and any(value.name == "HappyCubeEvent" for value in request.values)):
        match.cubes.add(player)
        with player.lobby.changing(player.account) as [profile]:
            profile.cubes += 1
        player.channel.send(views.cubes(player))


@on("Room_OrderTypeIWillDieTetris")
def out(player: Client, request) -> None:
    room = player.room
    figures = Figures(not request.out, *(
        min(max(0, getattr(request, field.name)), MOST) for field in fields(Figures)[1:]))
    if room.match and room.match.drop(player, figures):
        settle(room)
        show_game(room)
        if not room.match:
            player.lobby.show(room)


def settle(room: Room) -> None:
    """Somebody is out: keep what the game brings those whose place is certain now, and end it
    when it is over."""
    match = room.match
    for player in match.book(room.host.lobby):
        if player.room is not room:
            show_result(player)
        elif not match.over:
            player.game.send(views.mini_report(player))
    if match.over:
        room.match = None
        end_game(room, match)


def end_game(room: Room, match: Match) -> None:
    """The result board comes after the records and before the news for the lobby: it shows the
    player's own progress by both."""
    log.info("room %d: %s", room.number, ", ".join(
        f"{place}. {player.name}" for player, place in match.places().items()))
    players = [player for player in room.players if player in match.teams]
    for player in players:
        result = match.results[player]
        for number, mission in MISSIONS.items():
            if mission.done(result.after) and not mission.done(result.before):
                player.game.send(pack("Room_OrderTypeMissionCompleteTetrisToC", mission=number,
                                      text=mission.text))
    if match.void:
        tell_room(room, pack("Room_OrderTypeGameInfoToC", judged=1, counts=0))
    tell_room(room, *views.reports(room, players))
    tell_room(room, views.board(match))
    if len(players) < len(room.players):
        show_watchers(room)
    for player in players:
        show_result(player)


def show_result(player: Client) -> None:
    """A game's TP and record, in the lobby."""
    if online := player.lobby.players.get(player.account):
        online.channel.send(views.points(online))
        player.lobby.tell(views.new_record(online))
