"""The channel socket: login, the lobby with its players and rooms, profiles, the shop."""
import asyncio
import logging
import re
import time

from ..rules.goods import EMBLEM, NICKNAME_CHANGE, PRODUCTS, TITLE
from ..rules.lobby import SEATS, Room
from ..rules.profile import Profile, Refused
from ..rules.rating import GRADES
from ..settings import FAREWELL, GRADE_REWARD, MAX_PLAYERS, SILENCE
from . import game, views
from .codec import Message, pack
from .connection import Connection, Handlers, broadcast
from .players import FAILED, Client, ClientLobby, report

BAD_TICKET, NO_NICKNAME = 1, 20005          # results of a login
WRONG_PASSWORD = "비밀번호가 틀렸습니다."
NO_PLACE = "게임 중이거나 빈자리가 없는 방입니다."
# Texts of Hangame's (10106, 10110 and 10123 in HgKor3.dll), in lines as wide as the notice.
FULL = "제한인원수가 넘어서\n참여할 수 없습니다.\n다른 경기장을 이용해\n주시기 바랍니다."
IN_USE = ("고객님의 ID가 사용중입니다.\nID도용의 우려가 있으니\n"
          "비밀번호를 확인한 후\n변경하시기 바랍니다.")
STOPS = "현재 임시 점검관계로 곧\n서비스가 중지됩니다.\n이용에 불편을 드려서\n죄송합니다."

log = logging.getLogger("tet4")
on = Handlers()


async def serve(lobby: ClientLobby, reader, writer) -> None:
    client = Connection(reader, writer)
    await client.exchange_shares()
    player = await log_in(client, lobby)
    if player is None:
        return
    try:
        while message := await asyncio.wait_for(client.receive(), SILENCE):
            if lobby.players.get(player.account) is player:     # and not sent away
                on.handle(player, message)
    finally:
        leave(player)


async def log_in(client: Connection, lobby: ClientLobby) -> Client | None:
    """The ticket, then the nickname, which a new player chooses here, then the channel."""
    account, gender, nickname = "", None, None
    launcher_piece_bag = False
    while message := await client.receive():
        if not message.layout:
            continue
        request = message.fields()
        match message.name:
            case "AuthToS":
                account = request.key.member
                gender, nickname, launcher_piece_bag = lobby.database.ticket_session(account, request.ticket)
                client.send(pack("AuthToC", login_result=0 if gender else BAD_TICKET))
                if not gender:
                    log.info("%s: no login for %r", client.name, account)
                    return None
                client.name = account
            case "Channel_GetUserIdByMemberIdToS":
                client.send(pack("Channel_GetUserIdToC", member=nickname or "",
                                 login_result=0 if nickname else NO_NICKNAME))
            case "Channel_CheckUserIdToS":
                client.send(check(lobby, request.member))
            case "Channel_MakeUserIdToS" if gender and not nickname:
                if valid(request.member) and lobby.database.rename(account, request.member):
                    nickname = request.member
                client.send(pack("Channel_MakeUserIdToC", member=request.member,
                                 result=int(not nickname)))
            case "Channel_EnterChannelByUserIdToS" if nickname:
                error = FULL if len(lobby.players) >= MAX_PLAYERS else (
                    None if await arrive(lobby, account) else IN_USE)
                if not error:
                    return enter(client, lobby, account, nickname, gender, launcher_piece_bag)
                client.send(pack("Channel_BanishToC", reason=error))    # and the client ends
    return None


async def arrive(lobby: ClientLobby, account: str) -> bool:
    """A player is in one channel only. Who comes from another may still be leaving that."""
    for _ in range(10):
        if lobby.database.arrive(account, lobby.number):
            return True
        await asyncio.sleep(0.2)
    return False


def enter(client: Connection, lobby: ClientLobby, account: str, name: str, gender: str,
          launcher_piece_bag: bool = False) -> Client:
    client.name = name
    profile = lobby.database.profile(account)
    player = Client(account, name, gender, profile, guild=profile.guild, lobby=lobby,
                    channel=client, launcher_piece_bag=launcher_piece_bag)
    client.send(pack("Channel_EnterChannelToC", **views.channel(lobby), room_size=SEATS))
    client.send(*views.own_record(player))
    client.send(views.cubes(player))
    client.send(views.day(player))
    lobby.tell(*views.arrival(player))
    lobby.players[account] = player
    log.info("%s has come: %d here", name, len(lobby.players))
    return player


def leave(player: Client) -> None:
    lobby = player.lobby
    if lobby.players.get(player.account) is not player:
        return
    if player.room:
        player.game.close()
        game.leave(player)
    forget_room(player)
    del lobby.players[player.account]
    lobby.database.depart(player.account)
    lobby.tell(views.departure(player))
    log.info("%s has gone: %d here", player.name, len(lobby.players))


def send_away(players: list[Client], reason: str, times: int = 3) -> None:
    """The clients show the reason, and end at a click. One in a room only goes back to the
    lobby, and has to hear it again there."""
    broadcast([player.channel for player in players], pack("Channel_BanishToC", reason=reason))
    if times > 1:
        asyncio.get_running_loop().call_later(2, send_away, players, reason, times - 1)


async def close(lobby: ClientLobby) -> None:
    """The server stops. Nobody loses a game by that."""
    for room in lobby.rooms.values():
        room.match = None
    send_away(list(lobby.players.values()), STOPS)
    end = time.monotonic() + FAREWELL
    while lobby.players and time.monotonic() < end:
        await asyncio.sleep(0.1)


def call_the_roll(lobby: ClientLobby) -> None:
    """The players hear what has run out, that a new day has begun, and what the operators have
    to say, and are asked for a word: a client that is there says one by itself."""
    grants = lobby.database.grants_since(lobby.last_grant)
    actions: dict[str, set[str]] = {}
    for _, account, action in grants:
        actions.setdefault(account, set()).add(action)
    for account, player in lobby.players.items():
        granted = actions.get(account, ())
        if granted or player.profile.outdated:
            old = player.profile
            with lobby.changing(account):
                pass                            # loading it has brought it up to date
            show_changes(player, old, inventory="grant-item" in granted)
            if "grant-cubes" in granted:
                player.channel.send(views.cubes(player))
    if grants:
        lobby.last_grant = grants[-1][0]
    for lobby.notice, text in lobby.database.notices(lobby.notice).items():
        lobby.tell(pack("Notice_NoticeToC", text=text, times=3))
    lobby.tell(pack("Channel_DetectGhostToC"))


# ---- The lobby

@on("Channel_GetMemberListToS")
def list_players(player: Client, _) -> None:
    players = player.lobby.players.values()
    player.channel.send(
        pack("Channel_GetMemberListToC", **views.channel(player.lobby),
             members=[views.member(each) for each in players]),
        pack("Channel_OrderTypeGetMemberListTetrisToC",
             profiles=[views.shown(each) for each in players]))


@on("Channel_GetRoomListToS")
def list_rooms(player: Client, _) -> None:
    player.channel.send(views.rooms(player.lobby))
    for room in player.lobby.rooms.values():
        if room.friends_only:
            player.lobby.show(room)


@on("Item_GetItemStateToS")
def lobby_opens(player: Client, _) -> None:
    """The reply lets the client stay. The shop's goods follow, for the dialogs of the lobby
    that sell some: the client itself asks for them only when the shop opens. The list is long,
    so all who come within a second get it together."""
    player.channel.send(pack("Item_GetItemStateToC"))
    newcomers = player.lobby.newcomers
    newcomers.append(player.channel)
    if len(newcomers) == 1:
        asyncio.get_running_loop().call_later(1, send_goods, newcomers)


def send_goods(newcomers: list[Connection]) -> None:
    broadcast(newcomers, views.goods())
    newcomers.clear()


@on("Chatting_HanChatStringToS")
def chat(player: Client, request) -> None:
    """For everybody, or from the tab Guild for the members of that."""
    line, players = request.chat, player.lobby.players.values()
    line.member = player.name
    if line.guild:
        line.guild = player.guild
        players = [each for each in players if each.guild == player.guild]
    broadcast([each.channel for each in players], pack("Chatting_HanChatStringToC", chat=line))


@on("Channel_OrderTypeRefreshMemberToS")
def refresh_member(player: Client, request) -> None:
    if member := player.lobby.find(request.member):
        player.channel.send(views.new_record(member))


on("Channel_ComplaintSvcKorToS")(report)


# ---- Rooms

def entrance(player: Client, room: Room) -> dict:
    """What the client needs to enter a room."""
    return dict(views.channel(player.lobby), **player.lobby.game_socket, room=room.number,
                title=room.title, password=room.password, limit=room.limit, options=room.options,
                k200e="G")


def forget_room(player: Client) -> None:
    """Close a room that the player created and never entered."""
    room, player.admitted = player.admitted, None
    if room and room.creator is player and not room.players:
        player.lobby.close(room)


@on("Channel_AutoEnterRoomToS", "Channel_CreateRoomToS")
def create_room(player: Client, request) -> None:
    """By the button of the lobby, or in a free place of the list: if somebody was faster there,
    the player joins that room. For Single Mode the options are empty: they came with the request
    before."""
    lobby = player.lobby
    forget_room(player)
    room = lobby.rooms.get(request.room)
    if (room and refusal(player, room, "") is None and not request.password
            and "F" not in room.options + request.options):
        player.admitted = room
        player.channel.send(pack("Channel_CreateRoomToC", **entrance(player, room)))
        return
    room = None
    if not request.options:
        room = player.admitted = Room(0, player, request.title, "", player.solo_options, 1)
    elif player.profile.may_create_room:
        room = lobby.create_room(player, request.room, request.title, request.password,
                                 request.options, request.limit)
    if room is None:
        player.channel.send(pack("Channel_CreateRoomToC", result=FAILED))
        return
    if room.number:
        with lobby.changing(player.account) as [profile]:
            profile.count_room()
        lobby.show(room)
    player.channel.send(pack("Channel_CreateRoomToC", **entrance(player, room)))


@on("Room_OrderTypeAutoEnterSingleModeRoomTetrisToS")
def single_mode(player: Client, request) -> None:
    player.solo_options = request.options
    player.channel.send(pack("Room_OrderTypeAutoEnterSingleModeRoomTetrisToC", **{
        **vars(request), **player.lobby.game_socket, "member": ""}))


def refusal(player: Client, room: Room | None, password: str) -> str | None:
    """Why the player may not join, if so."""
    if room is None or player.account in room.banished:
        return ""                           # the client has words of its own for that
    if room.password not in ("", password):
        return WRONG_PASSWORD
    return NO_PLACE if room.full else None


@on("Channel_GameJoinRoomToS")
def join_room(player: Client, request) -> None:
    room = player.lobby.rooms.get(request.room)
    error = refusal(player, room, request.password)
    if error is not None:
        player.channel.send(pack("Channel_GameJoinRoomToC", result=FAILED, error=error))
        return
    forget_room(player)
    player.admitted = room
    player.channel.send(pack("Channel_GameJoinRoomToC", **entrance(player, room)))


@on("Channel_InviteGameToMemberToS")
def invite(player: Client, request) -> None:
    room, target = player.room, player.lobby.find(request.target)
    if room and target and not target.room:
        target.channel.send(pack("Channel_InviteGameToMemberToC", member=player.name,
                                 room=room.number, message=request.message,
                                 password=room.password))
    else:
        player.channel.send(pack("Channel_ResponseInviteGameToC", member=request.target,
                                 inviter=player.name, answer=1))


@on("Channel_ResponseInviteGameToS")
def answer_invitation(player: Client, request) -> None:
    if inviter := player.lobby.find(request.inviter):
        inviter.channel.send(pack("Channel_ResponseInviteGameToC", member=player.name,
                                  inviter=inviter.name, answer=request.answer))


# ---- Profiles, emblems and titles, nicknames

@on("Channel_OrderTypeGetDisplayMemberInfoTetrisToS")
def show_profile(player: Client, request) -> None:
    player.channel.send(views.profile(player.lobby.database, request.member, request.kind))


@on("Channel_OrderTypeChangeDisplayMemberInfoToS")
def wear(player: Client, request) -> None:
    with player.lobby.changing(player.account) as [profile]:
        profile.wear(request.emblem, request.title)
    player.lobby.tell(views.new_decorations(player))


@on("Channel_RequestDeleteEmblemToS")
def delete_emblem(player: Client, request) -> None:
    throw_away(player, request.code, EMBLEM, "Channel_ResponseDeleteEmblemToC")


@on("Channel_RequestDeleteAliasToS")
def delete_title(player: Client, request) -> None:
    throw_away(player, request.code, TITLE, "Channel_ResponseDeleteAliasToC")


def throw_away(player: Client, code: str, kind: str, reply: str) -> None:
    if not code.startswith(kind):
        player.channel.send(pack(reply, code=code, done=0))
        return
    old = player.profile
    with player.lobby.changing(player.account) as [profile]:
        done = profile.items.pop(code, None) is not None
    player.channel.send(pack(reply, code=code, done=done))
    show_changes(player, old)


def valid(nickname: str) -> bool:
    """As the client has it: letters, digits and Hangul, and 4 to 12 bytes."""
    return (re.fullmatch("[a-zA-Z0-9가-힣]+", nickname) is not None
            and 4 <= len(nickname.encode("cp949", "replace")) <= 12)


def check(lobby: ClientLobby, nickname: str) -> Message:
    free = valid(nickname) and not lobby.database.account_of(nickname)
    return pack("Channel_CheckUserIdToC", member=nickname, result=int(not free))


@on("Channel_CheckUserIdToS")
def check_nickname(player: Client, request) -> None:
    player.channel.send(check(player.lobby, request.member))


@on("Channel_OrderTypeChangeUserIdTetrisToS")
def rename(player: Client, request) -> None:
    """The client asks twice. The player gets its record again, as its client keeps that by the
    name; for the others somebody goes and somebody comes."""
    lobby, old, new = player.lobby, player.name, request.member
    if new == old:
        return
    try:
        with lobby.changing(player.account) as [profile]:
            profile.spend(NICKNAME_CHANGE)
            if player.room or not valid(new) or not lobby.database.rename(player.account, new):
                raise Refused
    except Refused:
        player.channel.send(pack("Channel_OrderTypeChangeUserIdTetrisToC", old=old, member=new,
                                 result=1, message="위 닉네임은 사용하실 수 없습니다."))
        return
    log.info("%s is %s now", old, new)
    lobby.tell(views.departure(player), but=player)
    player.name = player.channel.name = new
    lobby.tell(*views.arrival(player), but=player)
    player.channel.send(pack("Channel_OrderTypeChangeUserIdTetrisToC", old=old, member=new))
    player.channel.send(*views.own_record(player))
    player.channel.send(views.inventory(player))


# ---- The shop

@on("Shop_GetShopInfoToS")
def list_goods(player: Client, _) -> None:
    player.channel.send(views.goods())


@on("Shop_GetInventoryInfoToS")
def list_inventory(player: Client, _) -> None:
    player.profile = player.lobby.database.profile(player.account)      # a gift may have come
    player.channel.send(views.inventory(player))


@on("Shop_GetPointInfoToS")
def show_points(player: Client, request) -> None:
    player.channel.send(pack("Shop_GetPointInfoToC", kind=request.kind,
                             amount=player.profile.points if request.kind == "TP" else 0))


@on("Shop_RequestCanPurchaseToS")
def open_purchase(player: Client, request) -> None:
    refunds = player.profile.refunds(PRODUCTS[request.code])
    player.channel.send(pack("Shop_ResponseCanPurchaseToC", code=request.code, refunds=[
        dict(code=code, amount=amount) for code, amount in refunds.items()]))


@on("Channel_CheckCharacterIdExistToS")
def find_receiver(player: Client, request) -> None:
    account = player.lobby.database.account_of(request.member)
    record = player.lobby.database.profile(account).record
    player.channel.send(pack(
        "Channel_CheckCharacterIdExistToC", member=request.member, result=int(not account),
        rating=record.rating, grade=record.grade, grade_name=GRADES[record.grade][0]))


@on("Shop_ReqBuyProductToS")
def buy(player: Client, request) -> None:
    lobby, old, done = player.lobby, player.profile, False
    product, owner = PRODUCTS.get(request.code), player.account
    if request.gift:
        owner = lobby.database.account_of(request.receiver)
    try:
        if not product or not owner or request.gift and not product.gift:
            raise Refused
        with lobby.changing(player.account, owner) as [buyer, receiver]:
            if request.gift:
                buyer.pay(product, request.quantity)
                for _ in range(request.quantity):
                    receiver.give(product.code, player.name, request.message)
            else:
                buyer.buy(product, request.quantity)
        done = True
    except Refused:
        pass
    player.channel.send(pack(
        "Shop_ResBuyProductToC", code=request.code, quantity=request.quantity, gift=request.gift,
        receiver=request.receiver, result=int(not done), status="C" if done else ""))
    show_changes(player, old)
    other = lobby.players.get(owner)
    if done and other not in (None, player):
        other.channel.send(views.inventory(other))


@on("Shop_RequestUseGiftToS")
def use_gift(player: Client, request) -> None:
    old, done = player.profile, False
    try:
        with player.lobby.changing(player.account) as [profile]:
            profile.use_gift(request.id)
        done = True
    except Refused:
        pass
    player.channel.send(pack("Shop_ResponseUseGiftToC", **vars(request), result=int(not done)))
    show_changes(player, old)


@on("Shop_RequestReserveSurrenderToS")
def leave_club(player: Client, request) -> None:
    """Once the days paid are over; or stay after all."""
    with player.lobby.changing(player.account) as [profile]:
        profile.leaving = request.renew == ord("N")
    player.channel.send(pack("Shop_ResponseReserveSurrenderToC", **vars(request)))
    player.channel.send(views.inventory(player))


@on("Shop_RequestChangeLiqidMethodToS")
def pay_otherwise(player: Client, _) -> None:
    """There is nothing but TP."""
    player.channel.send(pack("Shop_ResponseChangeLiqidMethodToC", result=1))


def show_changes(player: Client, old: Profile, *, inventory: bool = False) -> None:
    """What a product or the time has changed."""
    new = player.profile
    if new is old:
        return
    player.channel.send(views.points(player))
    if inventory or any(getattr(new, part) != getattr(old, part)
                        for part in ("items", "gifts", "payments", "club")):
        player.channel.send(views.inventory(player))
    player.channel.send(views.day(player))
    if (new.emblem, new.title) != (old.emblem, old.title):
        player.lobby.tell(views.new_decorations(player))
    if new.record != old.record:
        player.lobby.tell(views.new_record(player))
        if new.record.best_grade > old.record.best_grade:
            player.channel.send(pack("Channel_LevelUpRewardToC", tp=GRADE_REWARD * (
                new.record.best_grade - old.record.best_grade)))


@on("Shop_RequestUseHappyCubeHammerToS")
def open_cube(player: Client, _) -> None:
    try:
        with player.lobby.changing(player.account) as [profile]:
            prize = profile.open_cube(player.name)
    except Refused:
        player.channel.send(pack("Shop_ResponseUseHappyCubeHammerToC", result=1))
        return
    player.channel.send(pack("Shop_ResponseUseHappyCubeHammerToC", code=prize))
    player.channel.send(views.cubes(player))
    player.channel.send(views.inventory(player))
