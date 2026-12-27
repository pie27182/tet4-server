"""What clients are shown of the server's state: member rows and profiles, rooms and
the room list, the shop and the inventory.

Each function turns domain objects into a message's fields (a dict) or a whole
message. The client keeps the Tetris profile it is sent: the emblem and title it
shows, and one Single Mode record list per mode.
"""
import time
from functools import cache

from ..config import (ACCOMPLISHED, ARENA, CHANNEL_ID, CUBES, DAILY_POINTS, DAILY_ROOMS,
                      EMBLEM, GAME_ID, NEXT_PIECES, NO_MISSION, PLUS_HOST, RECORDS_SHOWN,
                      ROOM_EMPTY, ROOM_SLOTS, SINGLE_MODES, SUPER_HOST, TITLE, UNDER_WAY,
                      UNLIMITED_HOLD)
from ..domain.game import Play
from ..domain.goods import DECORATION_NAMES, FREE, GROUPS, PRODUCTS
from ..domain.lobby import Lobby, Player
from ..domain.missions import MISSION_OF, MISSIONS
from ..domain.rating import NAMES, Record, Result, today
from ..domain.records import Standing
from ..domain.room import Room, Settings
from ..domain.shop import Wallet
from ..protocol.codec import MESSAGES, STRUCTS, Message, pack


@cache
def channel(number: int) -> dict:
    """A channel's identity, as its lobby's messages carry it: the game, the arena and
    the ID the directory gave."""
    return dict(game_id=GAME_ID, sub_id=ARENA.encode(),
                channel_id=CHANNEL_ID.format(number).encode())


# --- players -------------------------------------------------------------------------

def record_fields(record: Record) -> dict:
    """A member's record as member rows and seats carry it: the client shows the grade's
    medal and name, the 내공 and the games, and keeps them to compare after a game
    (the exit dialog's totals compare k30e)."""
    return dict(plays=record.plays, wins=record.wins, losses=record.losses,
                k30e=record.rating, rating=record.rating, grade_name=NAMES[record.grade],
                grade=record.grade)


def member_row(lobby: Lobby, player: Player) -> dict:
    """A row of the lobby's member list (_MemberInfo): the member, its record and the
    room it is in, 0 in the lobby, which the list shows and an accepted invitation looks
    the room up by. The client accepted rows with k7e the member id again and k11e "M"."""
    room = player.room
    return dict(record_fields(lobby.shop.wallet(player.member_id).record),
                member=player.member_id, k7e=player.member_id, k11e=b"M",
                room=room.number if room and not room.single else 0)


def profile(lobby: Lobby, member_id: bytes) -> dict:
    """A member's Tetris profile (_TetrisMemberInfo): the grades, the best win streak,
    the emblem and title shown and the Single Mode records. Which of the grade fields
    draws which medal is not known, so each medal's candidates carry its grade."""
    wallet = lobby.shop.wallet(member_id)
    record = wallet.record
    return dict(member=member_id, best_grade=record.best_grade, grade=record.grade,
                best_grade_name=NAMES[record.best_grade], best_streak=record.best_streak,
                emblem=wallet.emblem.encode(), title=wallet.title.encode(),
                single_modes=[single_mode(mode, lobby.records.standing(member_id, mode))
                              for mode in range(SINGLE_MODES)])


def basic_info(record: Record) -> dict:
    """The member info dialog's record (_BasicMemberInfo): 내공 and grade, wins and
    losses (the dialog adds them up and works out the rate), the speeds in thousandths
    and the best combo."""
    return dict(best_grade=record.best_grade, wins=record.wins, losses=record.losses,
                rating=record.rating, grade=record.grade, grade_name=NAMES[record.grade],
                speed=round(record.speed * 1000), attack_speed=round(record.attack_speed * 1000),
                max_combo=record.max_combo)


def refresh(member_id: bytes, record: Record) -> Message:
    """A member's new record for everyone's member list; a player's own updates its
    profile panel."""
    return pack("Channel_OrderTypeRefreshMemberToC", member=member_id, plays=record.plays,
                wins=record.wins, losses=record.losses, rating=record.rating,
                grade_name=NAMES[record.grade], grade=record.grade)


def daily(lobby: Lobby, member_id: bytes) -> dict:
    """What a player did today and holds, as DayCntInfo and the game report carry it: the
    rooms created and allowed (the create dialog), the TP from games and the day's goal
    (the room's bar), plus and super room host, which make the player's rooms plus and
    super rooms (in the middle of one, the client closes the host's room without them),
    unlimited hold and next."""
    wallet = lobby.shop.wallet(member_id)
    record, items = wallet.record.on(today()), wallet.items
    return dict(member=member_id, rooms=record.today_rooms, rooms_allowed=DAILY_ROOMS,
                tp=record.today_tp, tp_goal=DAILY_POINTS, plus=PLUS_HOST in items,
                super=SUPER_HOST in items, hold=UNLIMITED_HOLD in items,
                next=NEXT_PIECES in items)


def daily_info(lobby: Lobby, member_id: bytes) -> Message:
    """For the player itself, whenever that changes, and in a room, whose bar shows
    nothing from before the room."""
    return pack("Channel_OrderTypeDayCntInfoTetrisToC", daily(lobby, member_id))


def game_report(member_id: bytes, place: int, team: int, result: Result, play: Play,
                wallet: Wallet, void: bool) -> dict:
    """A player's line on the result board (_TetrisGameReport): the place and team, the
    grades and 내공 before and after (the board shows the change and plays the level-up when
    the grade rose), the part that the host's item added, with that item's badge, the
    game's statistics (the board shows those of the mode) and the TP earned, with the
    reward for a new grade."""
    before, after = result.before, result.after
    badge = "super_bonus" if SUPER_HOST in wallet.items else "plus_bonus"
    return dict(member=member_id, rank=place, team=team, void=void,
                grade_name=NAMES[after.grade], grade=before.grade, grade_after=after.grade,
                rating=before.rating, rating_after=after.rating, emblem=wallet.emblem.encode(),
                tp=result.tp + result.reward, reward_tp=result.reward, **{badge: result.bonus},
                speed=play.speed, attack_lines=play.attack_lines, max_combo=play.max_combo,
                attack_speed=play.attack_speed, cleared=play.cleared, time=play.time,
                percent=play.percent, skips=play.skips)


def score_report(member_id: bytes, record: Record) -> dict:
    """A player's record after a game (_MemberScoreReport), for the seats and the exit
    dialog's totals."""
    return dict(record_fields(record), member=member_id)


def single_mode(mode: int, standing: Standing, result: int = 0) -> dict:
    """One mode's records (_SingleModeInfo). The client always reads RECORDS_SHOWN results
    and compares a finished game with the first, so empty places are sent as 0."""
    top = (list(standing.top) + [(0, b"")] * RECORDS_SHOWN)[:RECORDS_SHOWN]
    return dict(mode=mode, values=[value for value, _ in top], dates=[date for _, date in top],
                rank=standing.rank, ranked=standing.ranked, plays=standing.plays, result=result)


def decorations(wallet: Wallet, kind: str) -> dict:
    """The emblems (kind EMBLEM) or titles (TITLE) a member owns, with the names the lists
    show and the missions they are for, the one shown and the slots."""
    shown = wallet.emblem if kind == EMBLEM else wallet.title
    return dict(items=[dict(code=code.encode(), name=DECORATION_NAMES.get(code, ""),
                            mission=MISSION_OF.get(code, NO_MISSION))
                       for code in wallet.items if code[1] == kind],
                shown=shown.encode(), slots=wallet.slots(kind))


def missions(record: Record) -> dict:
    """The missions, and how far a member with this record is in each."""
    return dict(
        missions=[dict(mission=number, text=m.text, stars=m.stars,
                       benefit=dict(emblem=m.emblem, title=m.title))
                  for number, m in MISSIONS.items()],
        mission_states=[dict(mission=number, progress=m.progress(record),
                             state=ACCOMPLISHED if m.done(record) else UNDER_WAY)
                        for number, m in MISSIONS.items()])


def arrival(lobby: Lobby, player: Player) -> tuple[Message, Message]:
    """A member entering the channel, for the others: its row and its Tetris profile."""
    return (pack("Channel_AddMemberToC", {**channel(lobby.number), **member_row(lobby, player)}),
            pack("Channel_OrderTypeAddMemberTetrisToC", profile=profile(lobby, player.member_id)))


def departure(lobby: Lobby, member_id: bytes) -> Message:
    return pack("Channel_DeleteMemberToC", channel(lobby.number), member=member_id)


def own_record(lobby: Lobby, member_id: bytes) -> tuple[Message, Message]:
    """A member's own record on entering: the generic one (the client's own member
    data) and the Tetris profile, which Single Mode reads, with its emblems and titles
    and the missions, which the shop goes by."""
    wallet = lobby.shop.wallet(member_id)
    return (pack("Channel_GetMemberInfoToC", member=member_id),
            pack("Channel_OrderTypeGetMemberInfoTetrisToC", profile=profile(lobby, member_id),
                 emblems=decorations(wallet, EMBLEM), titles=decorations(wallet, TITLE),
                 **missions(wallet.record)))


def display_profile(lobby: Lobby, member_id: bytes, kind: int) -> Message:
    """A member's profile for the member info dialog, and a player's own mission, emblem
    and title lists."""
    wallet = lobby.shop.wallet(member_id)
    return pack("Channel_OrderTypeGetDisplayMemberInfoTetrisToC", member=member_id, kind=kind,
                basic=basic_info(wallet.record), profile=profile(lobby, member_id),
                emblems=decorations(wallet, EMBLEM), titles=decorations(wallet, TITLE),
                **missions(wallet.record))


def shown_decorations(member_id: bytes, wallet: Wallet) -> Message:
    """The emblem and title a member shows, for everyone's lobby."""
    return pack("Channel_OrderTypeChangeDisplayMemberInfoToC", member=member_id,
                emblem=wallet.emblem, title=wallet.title)


# --- rooms ---------------------------------------------------------------------------

def echo(settings: Settings, layout: str) -> dict:
    """The fields of the client's own that the message or structure `layout` carries
    back, as the creator's request had them."""
    names = (STRUCTS.get(layout) or MESSAGES[layout]).names
    return {name: value for name, value in settings.echo.items() if name in names}


def room_info(room: Room) -> dict:
    """A room as the room list shows it (_RoomInfo)."""
    s = room.settings
    return dict(echo(s, "_RoomInfo"), room=room.number, title=s.title, limit=room.limit,
                private=int(room.private), options=s.options, state=room.state,
                creator=room.creator, host=room.host, playing=int(room.game is not None),
                players=[dict(member=m.member_id, seat=m.seat) for m in room.members])


def room_news(room: Room) -> Message:
    """A room's new state, for the room list (a listed room only)."""
    return pack("Channel_RoomInfoToC", info=room_info(room))


def free_slot(number: int) -> Message:
    """A closed room: its slot in the room list is empty again."""
    return pack("Channel_RoomInfoToC", info=dict(room=number, state=ROOM_EMPTY))


def room_list(lobby: Lobby) -> list[dict]:
    """Every numbered slot of the room list: the client only updates rooms it has, so
    the empty slots are listed too, with their number alone."""
    rooms = lobby.rooms
    return [room_info(rooms[n]) if n in rooms and not rooms[n].single else dict(room=n)
            for n in range(1, ROOM_SLOTS + 1)]


# --- the shop ------------------------------------------------------------------------

@cache
def shop_info() -> Message:
    """The catalog: the tabs, the product groups on them, every product's price and the
    missions that emblems and titles are for. The free products are on no tab; the client
    names and draws a gift by them."""
    tabs: dict[str, list[str]] = {}
    for group, (tab, _) in GROUPS.items():
        tabs.setdefault(tab, []).append(group)
    products = [*PRODUCTS.values(), *FREE.values()]
    groups: dict[str, list[str]] = {}
    for product in products:
        groups.setdefault(product.group, []).append(product.code)
    return pack(
        "Shop_GetShopInfoToC",
        boards=[dict(code=tab, groups=codes) for tab, codes in tabs.items()],
        groups=[dict(code=group, products=codes) for group, codes in groups.items()],
        products=[dict(code=p.code, currency=b"TP", price=p.price, gift=p.gift,
                       per_piece=p.period[0] == "C") for p in products],
        missions=[dict(mission=MISSION_OF[item], code=p.code)
                  for p in products for item in p.items if item in MISSION_OF])


def inventory(wallet: Wallet) -> Message:
    """The inventory: items, emblems and titles, each a period item (kind T, with start
    and end dates) or one with uses (kind C), the gift box, and the TP the lobby shows."""
    shelves: dict[str, list[dict]] = {"1": [], EMBLEM: [], TITLE: []}
    for item in wallet.items.values():
        timed = item.end > 0
        shelves.get(item.code[1], shelves["1"]).append(dict(
            code=item.code, kind=b"T" if timed else b"C", count=item.count,
            start=_date(item.start) if timed else b"", end=_date(item.end) if timed else b""))
    return pack(
        "Shop_GetInventoryInfoToC",
        items=dict(items=shelves["1"]),
        emblems=dict(items=shelves[EMBLEM], slots=wallet.slots(EMBLEM)),
        titles=dict(items=shelves[TITLE], slots=wallet.slots(TITLE)),
        gifts=dict(items=[dict(id=g.id, code=g.code, sender=g.sender.encode("latin-1"),
                               message=g.message.encode("latin-1"), received=_date(g.received))
                          for g in wallet.gifts]),
        points=[dict(kind=b"TP", amount=wallet.points)], now=_date(time.time()))


def cubes(wallet: Wallet) -> Message:
    """The Happy Cubes a player has to open, which the lobby and the room show; the client
    adds one won in a game itself."""
    return pack("Channel_GaeaPrizeDataSvcKorToC", event=CUBES, value=wallet.cubes)


def points(wallet: Wallet, kind: bytes = b"TP") -> Message:
    return pack("Shop_GetPointInfoToC", kind=kind, amount=wallet.points if kind == b"TP" else 0)


def points_changed(before: int, after: int) -> Message:
    """A new TP balance, which the lobby shows."""
    return pack("Shop_ChangePointInfoToC", kind=b"TP", before=before, amount=after)


def _date(t: float) -> bytes:
    return time.strftime("%Y%m%d%H%M%S", time.localtime(t)).encode()
