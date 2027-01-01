"""What the players see of the server's state, as the client's messages and their parts."""
import time
from functools import cache

from ..rules.goods import (EMBLEM, GRADE_EMBLEM, NAMES, NEXT, PLUS_HOST, PRODUCTS, SUPER_HOST,
                           TITLE, UNLIMITED_HOLD)
from ..rules.lobby import ROOMS, Lobby, Player, Room
from ..rules.match import Figures, Match, Mode
from ..rules.missions import MISSION_OF, MISSIONS
from ..rules.profile import Payment, Profile, Record
from ..rules.rating import GRADES
from ..settings import DAILY_POINTS, DAILY_ROOMS
from .codec import Message, pack

GAME = "TET4"
ARENA = "0015A"                         # the only one in the client's own list: 자유서버
CHANNEL = GAME + ARENA + "{:03}"        # a channel's ID, by its number
EMPTY, WAITING, PLAYING = 0, 4, 5       # a room's state; full counts as playing
SPEED = "00"                            # level 1: this client has no button for others
NO_MISSION = 0xFFFFFFFF
UNDER_WAY, ACCOMPLISHED = 10, 99
TABS = {"tickets": "BDT001", "items": "BDT002", "decorations": "BDT003"}


def channel(lobby: Lobby) -> dict:
    return dict(game_id=GAME, sub_id=ARENA, channel_id=CHANNEL.format(lobby.number))


# ---- Players

def record(record: Record) -> dict:
    return dict(plays=record.plays, wins=record.wins, losses=record.losses, rating=record.rating,
                grade=record.grade, grade_name=GRADES[record.grade][0])


def member(player: Player) -> dict:
    """A row of the lobby's list."""
    return dict(record(player.profile.record), member=player.name, gender=player.gender,
                guild=player.guild, room=player.room.number if player.room else 0)


def shown(player: Player) -> dict:
    """What the list takes of a player's Tetris profile."""
    return dict(member=player.name, emblem=player.profile.emblem, title=player.profile.title)


def school(profile: Profile) -> dict:
    """The player's school, as the client's profile shows it."""
    return dict(name=profile.school, rank=profile.school_rank)


def tetris(database, name: str, profile: Profile) -> dict:
    """All of it, for the player itself and for the window that shows it."""
    own = profile.record
    return dict(member=name, school=school(profile), emblem=profile.emblem,
                title=profile.title, grade=own.grade, best_grade=own.best_grade,
                best_grade_name=GRADES[own.best_grade][0], best_streak=own.best_streak,
                single_modes=[single_mode(database, profile, mode) for mode in range(3)])


def single_mode(database, profile: Profile, mode: int, result: int = 0) -> dict:
    """The player's records in a mode; result is the one of the game just played."""
    solo = profile.solo[mode]
    rank, ranked = database.rank(mode, profile)
    values, dates = zip(*(solo.top + [[0, ""]] * 5)[:5])
    return dict(mode=mode, rank=rank, ranked=ranked, values=values, dates=dates, result=result,
                plays=solo.plays)


def belongings(profile: Profile) -> dict:
    """The emblems and titles with the missions, which the shop goes by."""
    def decorations(kind: str, shown: str, *codes: str) -> dict:
        codes += tuple(code for code in profile.items if code.startswith(kind))
        return dict(items=[dict(code=code, name=NAMES[code],
                                mission=MISSION_OF.get(code, NO_MISSION)) for code in codes],
                    shown=shown, slots=profile.slots(kind))

    return dict(
        emblems=decorations(EMBLEM, profile.emblem, GRADE_EMBLEM),
        titles=decorations(TITLE, profile.title),
        missions=[dict(mission=number, text=mission.text, stars=mission.stars,
                       benefit=dict(emblem=mission.emblem, title=mission.title))
                  for number, mission in MISSIONS.items()],
        mission_states=[dict(mission=number, progress=mission.progress(profile.record),
                             state=ACCOMPLISHED if mission.done(profile.record) else UNDER_WAY)
                        for number, mission in MISSIONS.items()])


def own_record(player) -> list[Message]:
    return [pack("Channel_GetMemberInfoToC", **member(player)),
            pack("Channel_OrderTypeGetMemberInfoTetrisToC", **belongings(player.profile),
                 profile=tetris(player.lobby.database, player.name, player.profile))]


def profile(database, name: str, kind: int) -> Message:
    """Anybody's profile. kind says which window asked."""
    account = database.account_of(name)
    profile = database.profile(account)
    own = profile.record
    basic = dict(best_grade=own.best_grade, wins=own.wins, losses=own.losses, rating=own.rating,
                 grade=own.grade, grade_name=GRADES[own.grade][0], max_combo=own.max_combo,
                 speed=round(own.speed * 1000), attack_speed=round(own.attack_speed * 1000),
                 gender=database.gender(account) or "", guild=profile.guild)
    return pack("Channel_OrderTypeGetDisplayMemberInfoTetrisToC", member=name, kind=kind,
                basic=basic, profile=tetris(database, name, profile), **belongings(profile))


def arrival(player) -> list[Message]:
    return [pack("Channel_AddMemberToC", **channel(player.lobby), **member(player)),
            pack("Channel_OrderTypeAddMemberTetrisToC", profile=shown(player))]


def departure(player) -> Message:
    return pack("Channel_DeleteMemberToC", **channel(player.lobby), member=player.name)


def new_record(player: Player) -> Message:
    return pack("Channel_OrderTypeRefreshMemberToC", member=player.name,
                **record(player.profile.record))


def new_decorations(player: Player) -> Message:
    return pack("Channel_OrderTypeChangeDisplayMemberInfoToC", **shown(player))


def today(player: Player) -> dict:
    """What it did today, and four of its items."""
    profile, effects = player.profile, player.profile.effects
    return dict(member=player.name, rooms=profile.rooms, rooms_allowed=DAILY_ROOMS,
                tp=profile.earned, tp_goal=DAILY_POINTS,
                plus=PLUS_HOST in effects, super=SUPER_HOST in effects,
                hold=UNLIMITED_HOLD in effects, next=NEXT in effects)


def game_report(player: Player) -> dict:
    """What a game report says of a player, with its school."""
    return dict(today(player), school=school(player.profile))


def day(player: Player) -> Message:
    return pack("Channel_OrderTypeDayCntInfoTetrisToC", **today(player))


def cubes(player: Player) -> Message:
    return pack("Channel_GaeaPrizeDataSvcKorToC", event=0xDA, value=player.profile.cubes)


# ---- Rooms

def room(room: Room) -> dict:
    return dict(
        room=room.number, title=room.title, limit=room.limit, private=bool(room.password),
        options=f"{room.options}{room.map:03}{SPEED}",
        creator=room.creator.name, host=room.host.name,
        state=EMPTY if not room.players else PLAYING if room.full else WAITING,
        playing=bool(room.match), k200e="G",
        players=[dict(member=player.name, seat=player.seat) for player in room.players])


def rooms(lobby: Lobby) -> Message:
    return pack("Channel_GetRoomListToC", **channel(lobby), room_count=ROOMS,
                rooms=[room(each) for each in lobby.rooms.values()])


def seated(player: Player) -> Message:
    return pack("Room_AddMemberToC", host=player.room.host.name, role="v4e", seat=player.seat,
                member=player.name, gender=player.gender, **record(player.profile.record))


def items(players: list[Player]) -> list[Message]:
    """At a game's start: who holds without a limit and sees all of the next pieces."""
    return [pack("Room_StartNewGameToC"), pack("Room_OrderTypeStartNewGameTetrisToC", items=[
        dict(member=player.name, hold=UNLIMITED_HOLD in player.profile.effects,
             next=NEXT in player.profile.effects) for player in players])]


def mini_report(player: Player) -> Message:
    """The new 내공, for a player who is out while others play on."""
    return pack("Room_OrderTypeMiniGameReportTetrisToC", member=player.name,
                room=player.room.number, rating=player.profile.record.rating,
                day=game_report(player))


def reports(room: Room, players: list[Player]) -> list[Message]:
    """After a game: the new records and days."""
    return [pack("Room_GameReportToC", members=[
                dict(record(player.profile.record), member=player.name) for player in players]),
            pack("Room_OrderTypeGameReportTetrisToC", room=room.number,
                 reports=[game_report(player) for player in players])]


def board(match: Match) -> Message:
    rows = []
    for player, place in match.places().items():
        result = match.results[player]
        figures = result.figures or Figures()
        bonus = "super_bonus" if SUPER_HOST in result.items else "plus_bonus"
        rows.append(dict(
            member=player.name, rank=place, team=match.teams[player], void=match.void,
            left=result.figures is None, emblem=result.emblem,
            grade=result.before.grade, grade_after=result.after.grade,
            grade_name=GRADES[result.after.grade][0],
            rating=result.before.rating, rating_after=result.after.rating,
            tp=result.points + result.reward, reward_tp=result.reward, **{bonus: result.bonus},
            speed=figures.speed, attack_lines=figures.attack_lines, cleared=figures.cleared,
            attack_speed=figures.attack_speed, max_combo=figures.max_combo, time=figures.time,
            percent=figures.percent, skips=figures.skips))
    return pack("Room_OrderTypeLetsGameEndTetrisToC", reports=rows)


def game(room: Room) -> dict | None:
    """What the launchers of those who sit the room's game out show of it (friends.py)."""
    match = room.match
    viewers = [player.account for player in room.players if match and player not in match.teams]
    if not viewers:
        return None

    def shown(player: Player) -> dict:
        own, result = player.profile, match.results.get(player)
        rating = f"{own.record.rating:,}"
        if result:
            rating += f" ({result.after.rating - result.before.rating:+})"
        return dict(seat=player.seat, name=player.name, team=match.teams[player], rating=rating,
                    grade=own.record.grade, title=NAMES.get(own.title, ""), out=player in match.out,
                    place=result.place if result else 0)

    return dict(
        viewers=viewers,
        playing={player.account: player.seat for player in match.teams if player not in match.out},
        shown=dict(game=int(match.started * 1000) % 0x7FFFFFFF + 1,
                   items=match.mode is Mode.ITEMS, players=[shown(each) for each in match.teams]))


# ---- The shop

@cache
def goods() -> Message:
    """The tabs with their product groups, and the products with their prices. What a Happy
    Cube may hold is on no tab: the client names a gift by it."""
    tabs, groups = {tab: {} for tab in TABS}, {}
    for code, product in PRODUCTS.items():
        groups.setdefault(product.group, []).append(code)
        tabs.get(product.tab, {})[product.group] = True
    return pack(
        "Shop_GetShopInfoToC",
        boards=[dict(code=TABS[tab], groups=list(tabs[tab])) for tab in TABS],
        groups=[dict(code=group, products=codes) for group, codes in groups.items()],
        products=[dict(code=code, currency="TP", price=product.price, gift=product.gift,
                       per_piece=product.uses > 0, monthly=product.club, items=product.items)
                  for code, product in PRODUCTS.items()],
        missions=[dict(mission=MISSION_OF[item], code=code) for code, product in PRODUCTS.items()
                  for item in product.items if item in MISSION_OF])


def inventory(player: Player) -> Message:
    profile = player.profile
    shelves = {EMBLEM: [], TITLE: [], "": []}
    for code, item in profile.items.items():
        kept = (dict(kind="T", start=_date(item.start), end=_date(item.end)) if item.end
                else dict(kind="C", count=item.count))
        shelves[code[:2] if code[:2] in shelves else ""].append(dict(kept, code=code))
    return pack(
        "Shop_GetInventoryInfoToC", items=dict(items=shelves[""]),
        emblems=dict(items=shelves[EMBLEM], slots=profile.slots(EMBLEM)),
        titles=dict(items=shelves[TITLE], slots=profile.slots(TITLE)),
        gifts=dict(items=[dict(id=gift.id, code=gift.code, sender=gift.sender,
                               message=gift.message, received=_date(gift.received))
                          for gift in profile.gifts]),
        membership=membership(profile), points=[dict(kind="TP", amount=profile.points)],
        now=_date(time.time()))


def membership(profile: Profile) -> dict:
    """The club, and what was paid for clubs."""
    def paid(payment: Payment) -> dict:
        return dict(id=1, code=payment.code, name=PRODUCTS[payment.code].name, paid_by="TP",
                    price=payment.price, discount=payment.refund,
                    state=ord("R" if profile.leaving else "Y"),
                    start=_date(payment.start), end=_date(payment.end))

    payments = [paid(payment) for payment in profile.payments]
    if not profile.club:
        return dict(payments=payments)
    return dict(club=payments[-1], payments=payments, next_payment=payments[-1]["end"])


def points(player: Player) -> Message:
    return pack("Shop_ChangePointInfoToC", kind="TP", amount=player.profile.points)


def _date(seconds: float) -> str:
    return time.strftime("%Y%m%d%H%M%S", time.localtime(seconds))
