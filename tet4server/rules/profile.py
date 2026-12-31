"""What the server keeps of a player."""
import json
import random
import time
from dataclasses import dataclass, field, replace

from ..settings import (CLUB_LEAST, DAILY_POINTS, DAILY_ROOMS, DAY_STARTS, GIFT_DAYS,
                        GRADE_REWARD, START_POINTS)
from .goods import (ADDED_RATING, CUBE, EMBLEM, GRADE_EMBLEM, HAMMER, LIMITS, NO_RATING,
                    PRODUCTS, RECORD_ERASER, ROOM_HOSTS, SLOTS, THIRTY_DAYS, TITLE, Product)
from .missions import MISSION_OF, MISSIONS
from .rating import grade

MARATHON, FORTY_LINES, ULTRA = range(3)     # the Single Modes
FOR_EVER = time.mktime((2099, 12, 31, 23, 59, 59, 0, 0, -1))


class Refused(Exception):
    """The player may not have this."""


@dataclass
class Item:
    start: float = 0
    end: float = 0              # when it runs out; 0: when its uses do
    count: int = 0              # uses, or how many the player has of one that lasts for ever


@dataclass
class Gift:
    id: int
    code: str                   # a product's
    sender: str                 # the player itself for one from the game
    message: str
    received: float


@dataclass
class Payment:
    """For the 30 days of a club."""
    code: str                   # a product's
    start: float
    end: float
    price: int
    refund: int                 # so much of the price was there already


@dataclass
class Record:
    """The multiplayer record."""
    rating: int = 0
    best_grade: int = 0
    wins: int = 0
    losses: int = 0
    streak: int = 0
    best_streak: int = 0
    max_combo: int = 0
    speed: float = 0            # lines a minute (평속) and lines sent a minute (공속), on
    attack_speed: float = 0     # average over the games
    measured: int = 0           # that counted for it

    @property
    def grade(self) -> int:
        return grade(self.rating)

    @property
    def plays(self) -> int:
        return self.wins + self.losses

    def count(self, won: bool, combo: int = 0) -> None:
        """One more game."""
        self.wins += won
        self.losses += not won
        self.streak = self.streak + 1 if won else 0
        self.best_streak = max(self.streak, self.best_streak)
        self.max_combo = max(combo, self.max_combo)

    def measure(self, speed: float, attack_speed: float) -> None:
        """One more game for the averages, which go over the last 100 and the last 10."""
        for name, value, most in ("speed", speed, 100), ("attack_speed", attack_speed, 10):
            games = min(self.measured, most)
            setattr(self, name, (getattr(self, name) * games + value) / (games + 1))
        self.measured += 1


@dataclass
class Solo:
    """The games of one Single Mode."""
    plays: int = 0
    top: list = field(default_factory=list)     # the five best: [score or time, date]


@dataclass
class Profile:
    points: int = START_POINTS
    items: dict[str, Item] = field(default_factory=dict)
    emblem: str = GRADE_EMBLEM  # the ones it shows
    title: str = ""
    guild: str = ""             # its name; whoever has the same is in it, too
    school: str = ""            # its name; "" when no school
    school_rank: int = 0        # in it; 0 when not ranked
    record: Record = field(default_factory=Record)
    solo: list[Solo] = field(default_factory=lambda: [Solo(), Solo(), Solo()])
    cubes: int = 0              # Happy Cubes to open
    gifts: list[Gift] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)
    club: str = ""              # the product of the club that it is in
    leaving: bool = False       # that one, once the days paid are over
    day: str = ""               # the day of these two:
    rooms: int = 0              # rooms created
    earned: int = 0             # TP from games

    @classmethod
    def load(cls, text: str) -> "Profile":
        saved = json.loads(text)
        profile = cls(**saved)
        if saved:               # nothing is for a new player
            profile.record = Record(**profile.record)
            profile.items = {code: Item(**item) for code, item in profile.items.items()}
            profile.gifts = [Gift(**gift) for gift in profile.gifts]
            profile.payments = [Payment(**payment) for payment in profile.payments]
            profile.solo = [Solo(**solo) for solo in profile.solo]
        profile.update()
        return profile

    def dump(self) -> str:
        return json.dumps(self, default=vars)

    @property
    def outdated(self) -> bool:
        """Whether something has run out, or a day begun, since it was loaded."""
        fresh = replace(self)
        fresh.update()
        return fresh != self

    def update(self) -> None:
        """Pay again for a club, drop what has run out, and begin a new day."""
        now = time.time()
        today = time.strftime("%Y-%m-%d", time.localtime(now - DAY_STARTS * 3600))
        while self.club and self.payments[-1].end <= now:
            try:
                if self.leaving:
                    raise Refused
                self._pay_club(PRODUCTS[self.club], self.payments[-1].end)
            except Refused:
                self.club, self.leaving = "", False
        self.items = {code: item for code, item in self.items.items()
                      if item.count > 0 or item.end > now}
        self.gifts = [gift for gift in self.gifts if gift.received > now - GIFT_DAYS * 86400]
        if self.emblem not in self.items:
            self.emblem = GRADE_EMBLEM
        if self.title not in self.items:
            self.title = ""
        if self.day != today:
            self.day, self.rooms, self.earned = today, 0, 0

    @property
    def effects(self) -> set[str]:
        """The items that work for it: its own and those of its club."""
        return {*self.items, *(PRODUCTS[self.club].items if self.club else ())}

    @property
    def room_host(self) -> bool:
        """Whether an item lets it create any number of rooms a day."""
        return not ROOM_HOSTS.isdisjoint(self.effects)

    @property
    def may_create_room(self) -> bool:
        return self.room_host or self.rooms < DAILY_ROOMS

    def count_room(self) -> None:
        self.rooms += not self.room_host

    def slots(self, kind: str) -> int:
        """For emblems or titles."""
        extra = self.items.get(SLOTS[kind], Item())
        return min(4 + 4 * extra.count, 40)

    def add_rating(self, change: int) -> int:
        """Change the 내공; the TP that a new grade brought."""
        record = self.record
        record.rating = max(record.rating + change, 0)
        reward = GRADE_REWARD * max(record.grade - record.best_grade, 0)
        record.best_grade = max(record.grade, record.best_grade)
        self.points += reward
        return reward

    def earn(self, points: int) -> int:
        """TP from a game, as far as the day's goal allows; how much it was."""
        points = min(points, max(DAILY_POINTS - self.earned, 1))
        self.earned += points
        self.points += points
        return points

    def pay(self, product: Product, quantity: int) -> None:
        if product.price * quantity > self.points or product.tab == "cube":
            raise Refused
        self.points -= product.price * quantity

    def buy(self, product: Product, quantity: int) -> None:
        """For itself."""
        if product.club:
            self.join(product)
            return
        self.pay(product, quantity)
        for _ in range(quantity):
            self.add(product)

    def refunds(self, product: Product) -> dict[str, int]:
        """What joining a club brings back, by product: the days left of the club before it
        and of the items that it has too, at the price of 30."""
        if not product.club:
            return {}
        ends = {THIRTY_DAYS[code]: self.items[code].end
                for code in product.items if code in self.items}
        if self.club:
            ends[self.club] = self.payments[-1].end
        return {code: int(PRODUCTS[code].price * (end - time.time()) / PRODUCTS[code].seconds)
                for code, end in ends.items()}

    def join(self, product: Product) -> None:
        """Enter a club, which ends what it replaces."""
        now = time.time()
        refund = min(sum(self.refunds(product).values()), product.price - CLUB_LEAST)
        if self.club:
            self.payments[-1].end = now
        self.items = {code: item for code, item in self.items.items()
                      if code not in product.items}
        self.club, self.leaving = product.code, False
        self._pay_club(product, now, refund)

    def _pay_club(self, product: Product, start: float, refund: int = 0) -> None:
        if product.price - refund > self.points:
            raise Refused
        self.points += product.points + refund - product.price
        self.payments = [*self.payments, Payment(
            product.code, start, start + product.seconds, product.price, refund)]

    def add(self, product: Product) -> None:
        """Have a product; what comes with it goes into the inventory or acts at once."""
        self.points += product.points
        for code in product.items:
            if (code in LIMITS and not LIMITS[code](self.record)
                    or code in MISSION_OF and not MISSIONS[MISSION_OF[code]].done(self.record)):
                raise Refused
            if code in ADDED_RATING:
                self.add_rating(ADDED_RATING[code])
            elif code == NO_RATING:
                self.record.rating = 0
            elif code == RECORD_ERASER:
                self.record = Record(self.record.rating, self.record.best_grade)
            else:
                self._keep(code, product)

    def _keep(self, code: str, product: Product) -> None:
        now = time.time()
        item = self.items.setdefault(code, Item(now))
        if item.end == FOR_EVER and code not in SLOTS.values():
            raise Refused
        if product.seconds:
            item.end = max(item.end, now) + product.seconds
        else:
            item.count += product.uses or 1
            item.end = 0 if product.uses else FOR_EVER

    def wear(self, emblem: str, title: str) -> None:
        """Show these; "" is no title."""
        for code, kind, always in (emblem, EMBLEM, GRADE_EMBLEM), (title, TITLE, ""):
            if code != always and (code not in self.items or not code.startswith(kind)):
                raise Refused
        self.emblem, self.title = emblem, title

    def spend(self, code: str) -> None:
        """One use of an item."""
        if code not in self.items:
            raise Refused
        self.items[code].count -= 1

    def give(self, code: str, sender: str, message: str = "") -> None:
        """Put a product into the gift box."""
        number = max([time.time_ns(), *(gift.id + 1 for gift in self.gifts)])
        self.gifts.append(Gift(number, code, sender, message, time.time()))

    def use_gift(self, number: int) -> None:
        gift = next((gift for gift in self.gifts if gift.id == number), None)
        if gift is None:
            raise Refused
        self.gifts.remove(gift)
        self.add(PRODUCTS[gift.code])

    def open_cube(self, name: str) -> str:
        """Break a Happy Cube with a hammer; the product in it, which goes to the gift box.
        The dearer, the rarer: the original's odds are not known."""
        if not self.cubes:
            raise Refused
        self.spend(HAMMER)
        self.cubes -= 1
        prize, = random.choices(CUBE, [1 / product.price for product in CUBE])
        self.give(prize.code, name)
        return prize.code

    def solo_game(self, mode: int, result: int) -> None:
        """A Single Mode game is over; result 0: the forty lines were not cleared."""
        solo = self.solo[mode]
        solo.plays += 1
        if result:
            solo.top = sorted([*solo.top, [result, time.strftime("%Y.%m.%d")]],
                              reverse=mode != FORTY_LINES)[:5]
