"""The shop's products, read from goods.txt, and the items that the rules know."""
import re
from dataclasses import dataclass
from pathlib import Path

from .rating import DEMON, GOD, SUPERMAN

PLUS_HOST, SUPER_HOST = "T10003", "T10006"  # the host's room is a plus or super room
ROOM_HOSTS = {PLUS_HOST, SUPER_HOST, "T10014"}
UNLIMITED_HOLD, NEXT = "T10004", "T10005"
HAMMER = "T10015"                           # opens a Happy Cube
RECORD_ERASER, NO_RATING = "T10016", "T10019"
ADDED_RATING = {"T10017": 1000, "T10018": 2000}
NICKNAME_CHANGE = "T10020"
RATING_TIME = {"T10021", "T10022"}          # twice the 내공 won
GRADE_EMBLEM = "T20000"                     # the medal of the grade: everyone has this emblem
GOLD_COIN = "T20039"                        # an emblem that brings more TP
EMBLEM, TITLE = "T2", "T3"                  # how the codes of emblems and titles begin
SLOTS = {EMBLEM: "T90002", TITLE: "T90003"}     # four more of them
# Thirty days of each item that a club has too.
THIRTY_DAYS = {PLUS_HOST: "PU0HT10003D030", UNLIMITED_HOLD: "PF0HT10004D030",
               NEXT: "PF0HT10005D030"}

# Items for some players only. The client says so itself before it asks for one.
LIMITS = {
    **dict.fromkeys([*ADDED_RATING, "T30060"], lambda record: record.grade <= DEMON),
    **dict.fromkeys(RATING_TIME, lambda record: record.grade < SUPERMAN),
    **dict.fromkeys(["T20053", "T30056"], lambda record: record.grade == GOD),
    "T20054": lambda record: record.losses >= 100,
}


@dataclass(frozen=True)
class Product:
    group: str
    period: str
    price: int
    tab: str
    items: tuple[str, ...]
    points: int                 # TP that come back with it
    name: str

    @property
    def code(self) -> str:
        return self.group + self.period

    @property
    def uses(self) -> int:
        return int(self.period[1:]) if self.period[0] == "C" else 0

    @property
    def seconds(self) -> int:
        """How long it lasts; 0: for ever."""
        return int(self.period[1:]) * {"D": 86400, "H": 3600}.get(self.period[0], 0)

    @property
    def club(self) -> bool:
        """Whether it goes on until the player leaves."""
        return self.group.startswith("PM")

    @property
    def gift(self) -> bool:
        """Whether it may be given to another player."""
        return self.group[3:5] == "HT" and not self.club


def _read(lines: list[str]):
    tab = ""
    for line in lines:
        if line.startswith("["):
            tab = line.strip("[]")
        elif line.startswith("P"):
            group, rest = line.split(maxsplit=1)
            prices, items, points, name = re.fullmatch(
                r"((?:\w{4}:\d+ +)+)((?:T\d{5} )*)(?:\+(\d+) )? *(.*)", rest).groups()
            for price in prices.split():
                period, points_asked = price.split(":")
                yield Product(group, period, int(points_asked), tab,
                              tuple(items.split()) or ("T" + group[5:],), int(points or 0), name)


PRODUCTS = {product.code: product for product in _read(
    Path(__file__).with_name("goods.txt").read_text("utf-8").splitlines())}
NAMES = {GRADE_EMBLEM: "게임등급",
         **{item: product.name for product in PRODUCTS.values() for item in product.items}}
CUBE = [product for product in PRODUCTS.values() if product.tab == "cube"]
