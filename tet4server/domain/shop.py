"""The players' wallets: Tetris Points (TP), earned in games and spent in the shop, the
items that products put in the inventory (내 아이템), Happy Cubes (해피큐브), the gift box
(선물함) and the multiplayer record.
"""
import asyncio
import json
import logging
import math
import random
import re
import time
from dataclasses import asdict, dataclass, field, replace

from ..config import (DAILY_ROOMS, DECORATION_SLOTS, EMBLEM, EXTRA_SLOTS, GIFT_DAYS, HAMMER,
                      MAX_DECORATION_SLOTS, MAX_QUANTITY, NICKNAME_BYTES, NICKNAME_CHANGE,
                      NICKNAME_PATTERN, ROOM_HOSTS, START_POINTS, TITLE)
from ..storage import Database
from .goods import FREE, INSTANT, LIMITS, PRODUCTS, Product
from .rating import Record, Result, today

log = logging.getLogger("tet4.shop")

PERMANENT = time.mktime((2099, 12, 31, 23, 59, 59, 0, 0, -1))


@dataclass
class Item:
    """An inventory item: one held until `end`, or one with `count` uses. An item held
    for ever counts how many more of it were bought: slots add up."""
    code: str
    start: float = 0.0
    end: float = 0.0
    count: int = 0


@dataclass
class Gift:
    """A product in the gift box, put to use when the player opens it. The client shows one
    the player sent itself as the game's own gift, with the Tetris logo for the sender."""
    id: int
    code: str
    received: float
    sender: str
    message: str = ""


@dataclass
class Wallet:
    points: int = START_POINTS
    items: dict[str, Item] = field(default_factory=dict)
    title: str = ""            # the title (T3xxxx) and emblem (T2xxxx) the player shows
    emblem: str = ""
    record: Record = Record()  # the multiplayer record
    cubes: int = 0             # Happy Cubes won and not opened yet
    gifts: list[Gift] = field(default_factory=list)

    def slots(self, kind: str) -> int:
        """The slots for emblems (kind EMBLEM) or titles (TITLE)."""
        extra = self.items.get(EXTRA_SLOTS[kind])
        return min(DECORATION_SLOTS * (2 + extra.count if extra else 1), MAX_DECORATION_SLOTS)

    @property
    def rooms_left(self) -> float:
        """How many rooms the player may still create today: any number with a room-host
        item."""
        if any(item in self.items for item in ROOM_HOSTS):
            return math.inf
        return DAILY_ROOMS - self.record.on(today()).today_rooms

    def may_have(self, product: Product, quantity: int) -> bool:
        """Whether the product is for this player. Each one is tested on the record the
        one before leaves: a 내공 item may lift a player past its own limit."""
        record = self.record
        for code in product.items * quantity:
            if code in LIMITS and not LIMITS[code](record):
                return False
            if code in INSTANT:
                record = INSTANT[code](record)
        return True

    def add(self, product: Product, quantity: int, now: float) -> None:
        for code in product.items * quantity:
            if code in INSTANT:
                record = INSTANT[code](self.record)
                self.record = replace(record, best_grade=max(record.best_grade, record.grade))
                continue
            item = self.items.setdefault(code, Item(code, start=now))
            if product.period[0] == "C":
                item.count += int(product.period[1:])
            elif product.seconds is None:
                item.count += item.end > 0
                item.end = PERMANENT
            else:
                item.end = max(item.end, now) + product.seconds
        self.points += product.bonus * quantity

    def give(self, code: str, sender: str, message: str = "") -> Gift:
        """Put a product in the gift box."""
        number = max([time.time_ns(), *(gift.id + 1 for gift in self.gifts)])
        gift = Gift(number, code, time.time(), sender, message)
        self.gifts.append(gift)
        return gift

    def expire(self, now: float) -> None:
        self.items = {code: item for code, item in self.items.items()
                      if item.count > 0 or item.end > now}
        self.gifts = [g for g in self.gifts if g.received + GIFT_DAYS * 86400 > now]
        if self.title not in self.items:
            self.title = ""
        if self.emblem not in self.items:
            self.emblem = ""


class Shop:
    """Players' wallets. With a database, the database holds them: every change reads
    the wallet, changes it and writes it back in one transaction, so channels in other
    processes never undo each other's changes, and the wallets of the players in this
    channel are kept here to read. Without one, wallets last until the server stops."""

    def __init__(self, db: Database | None = None):
        self._db = db
        self._wallets: dict[bytes, Wallet] = {}
        self._nicknames: dict[bytes, bytes] = {}    # the changed ones, without a database

    async def load(self, member_id: bytes) -> None:
        """Read a player's wallet, on entering the channel."""
        if self._db:
            row = await asyncio.to_thread(self._db.load_wallet, member_id.decode("latin-1"))
            self._wallets[member_id] = _wallet(row)
        else:
            self._wallets.setdefault(member_id, Wallet())

    def forget(self, member_id: bytes) -> None:
        """A player left the channel: the database keeps the wallet."""
        if self._db:
            self._wallets.pop(member_id, None)

    def wallet(self, member_id: bytes) -> Wallet:
        """A player's wallet to read; one never changed is a new player's."""
        wallet = self._wallets.get(member_id) or Wallet()
        wallet.expire(time.time())
        return wallet

    def owns(self, member_id: bytes, item: str) -> bool:
        return item in self.wallet(member_id).items

    async def _change(self, member_id: bytes, change):
        """change(wallet) on the player's current wallet, kept; its result."""
        if self._db is None:
            wallet = self._wallets.setdefault(member_id, Wallet())
            wallet.expire(time.time())
            return change(wallet)
        name = member_id.decode("latin-1")

        def read_change_write():
            wallet = _wallet(self._db.load_wallet(name))
            wallet.expire(time.time())
            result = change(wallet)
            self._db.save_wallet(name, _row(wallet))
            return result, wallet

        result, wallet = await self._db.write(self._db.transaction, read_change_write)
        if member_id in self._wallets:          # the player may have left by now
            self._wallets[member_id] = wallet
        return result

    async def buy(self, member_id: bytes, code: str, quantity: int,
                  receiver: bytes | None = None, message: bytes = b"") -> bool:
        """Buy `quantity` of a product with TP, for the player or as gifts for `receiver`,
        if there are such a product and receiver, enough TP, and it is for the player."""
        product = PRODUCTS.get(code)
        if (product is None or not 1 <= quantity <= MAX_QUANTITY
                or receiver is not None and await self.find(receiver) is None):
            return False

        def pay(wallet: Wallet) -> bool:
            if (wallet.points < product.price * quantity
                    or receiver is None and not wallet.may_have(product, quantity)):
                return False
            wallet.points -= product.price * quantity
            if receiver is None:
                wallet.add(product, quantity, time.time())
            return True

        def give(wallet: Wallet) -> None:
            for _ in range(quantity):
                wallet.give(code, member_id.decode("latin-1"), message.decode("latin-1"))

        bought = await self._change(member_id, pay)
        if bought:
            log.info("%r bought %d x %s", member_id, quantity, code)
            if receiver is not None:
                await self._change(receiver, give)
        return bought

    async def find(self, member_id: bytes) -> Wallet | None:
        """The wallet of any player, in the channel or not, if there is such a player: one
        with an account or, without a database, one who has been in the channel."""
        if self._db is None:
            return self._wallets.get(member_id)
        name = member_id.decode("latin-1")
        if not await asyncio.to_thread(self._db.known, name):
            return None
        return _wallet(await asyncio.to_thread(self._db.load_wallet, name))

    async def nickname(self, account: bytes) -> bytes:
        """The name an account's player goes by: the account's own until it is changed."""
        if self._db is None:
            return self._nicknames.get(account, account)
        name = await asyncio.to_thread(self._db.nickname, account.decode("latin-1"))
        return name.encode("latin-1")

    async def may_rename(self, account: bytes, nickname: bytes) -> bool:
        """Whether an account's player may take a nickname: it is one, and no one else's."""
        if (len(nickname) not in NICKNAME_BYTES
                or not re.fullmatch(NICKNAME_PATTERN, nickname.decode("cp949", "replace"))):
            return False
        if self._db is None:
            return (nickname not in self._wallets
                    and (nickname == account or nickname not in self._nicknames))
        return await asyncio.to_thread(self._db.free, nickname.decode("latin-1"),
                                       account.decode("latin-1"))

    async def rename(self, member_id: bytes, account: bytes, nickname: bytes) -> bool:
        """Change a player's nickname, for one nickname change item, if it has one and may
        take that name."""
        def use(wallet: Wallet) -> None:
            wallet.items[NICKNAME_CHANGE].count -= 1

        if (not self.owns(member_id, NICKNAME_CHANGE)
                or not await self.may_rename(account, nickname)):
            return False
        if self._db is None:
            self._nicknames[account] = nickname
        elif not await self._db.write(self._db.transaction, self._db.rename,
                                      account.decode("latin-1"), nickname.decode("latin-1")):
            return False
        self._wallets[nickname] = self._wallets.pop(member_id)
        await self._change(nickname, use)
        return True

    async def win_cube(self, member_id: bytes) -> None:
        """A player won a Happy Cube in a game."""
        def win(wallet: Wallet) -> None:
            wallet.cubes += 1
        await self._change(member_id, win)

    async def open_cube(self, member_id: bytes) -> Gift | None:
        """Open a Happy Cube with a hammer: a prize for the gift box, if the player has
        both."""
        def strike(wallet: Wallet) -> Gift | None:
            hammer = wallet.items.get(HAMMER)
            if not wallet.cubes or not hammer:
                return None
            wallet.cubes -= 1
            hammer.count -= 1
            prize, = random.choices(list(FREE), [1 / p.price for p in FREE.values()])
            log.info("%r found %s in a Happy Cube", member_id, prize)
            return wallet.give(prize, member_id.decode("latin-1"))
        return await self._change(member_id, strike)

    async def use_gift(self, member_id: bytes, gift_id: int) -> bool:
        """Put a gift to use, if the player has it and it is for the player."""
        def use(wallet: Wallet) -> bool:
            gift = next((g for g in wallet.gifts if g.id == gift_id), None)
            product = gift and (PRODUCTS.get(gift.code) or FREE[gift.code])
            if not product or not wallet.may_have(product, 1):
                return False
            wallet.gifts.remove(gift)
            wallet.add(product, 1, time.time())
            return True
        return await self._change(member_id, use)

    async def show(self, member_id: bytes, emblem: str, title: str) -> bool:
        """Show an owned emblem and title; an empty code shows none."""
        def choose(wallet: Wallet) -> bool:
            if any(code and (code not in wallet.items or code[1] != kind)
                   for code, kind in ((emblem, EMBLEM), (title, TITLE))):
                return False
            wallet.title, wallet.emblem = title, emblem
            return True
        return await self._change(member_id, choose)

    async def discard(self, member_id: bytes, code: str, kind: str) -> tuple[bool, bool]:
        """Throw away an owned emblem (kind EMBLEM) or title (TITLE): whether it was
        thrown away, and whether it was the one shown (then none is)."""
        def remove(wallet: Wallet) -> tuple[bool, bool]:
            if code[1:2] != kind or code not in wallet.items:
                return False, False
            del wallet.items[code]
            shown = code in (wallet.emblem, wallet.title)
            wallet.expire(time.time())          # forgets the shown one
            return True, shown
        return await self._change(member_id, remove)

    async def earn(self, member_id: bytes, points: int) -> tuple[int, int]:
        """Add TP; the balance before and after."""
        def add(wallet: Wallet) -> tuple[int, int]:
            wallet.points += points
            return wallet.points - points, wallet.points
        return await self._change(member_id, add)

    async def finish_game(self, member_id: bytes, finish) -> tuple[Result, int, int]:
        """A finished game for a player: `finish(record)` gives its Result, which is kept
        with the TP it brings. The result, and the TP balance before and after."""
        def settle(wallet: Wallet) -> tuple[Result, int, int]:
            result = finish(wallet.record)
            before = wallet.points
            wallet.record = result.after
            wallet.points += result.tp + result.reward
            return result, before, wallet.points
        return await self._change(member_id, settle)

    async def count_room(self, member_id: bytes) -> None:
        """A player created a room: one of the day's, without a room-host item."""
        def count(wallet: Wallet) -> None:
            if wallet.rooms_left < math.inf:
                record = wallet.record.on(today())
                wallet.record = replace(record, today_rooms=record.today_rooms + 1)
        await self._change(member_id, count)


def _row(wallet: Wallet) -> dict[str, int | str]:
    """A wallet as its database row, the wallets table's columns by name."""
    return dict(points=wallet.points, title=wallet.title, emblem=wallet.emblem,
                cubes=wallet.cubes, record=json.dumps(asdict(wallet.record)),
                items=json.dumps([asdict(i) for i in wallet.items.values()]),
                gifts=json.dumps([asdict(g) for g in wallet.gifts]))


def _wallet(row: dict | None) -> Wallet:
    """A wallet from its database row; none is a new player's."""
    if row is None:
        return Wallet()
    known = vars(Record()).keys()       # an older version's record may have other fields
    return Wallet(row["points"], {i["code"]: Item(**i) for i in json.loads(row["items"])},
                  row["title"], row["emblem"],
                  Record(**{k: v for k, v in json.loads(row["record"]).items() if k in known}),
                  row["cubes"], [Gift(**g) for g in json.loads(row["gifts"])])
