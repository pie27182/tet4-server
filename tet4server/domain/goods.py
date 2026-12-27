"""What the shop (상점) sells, and what is only given away: the products of the client's own
catalog (Tet4/Shop/Data/ShopDataList.xml), which has their names, icons and descriptions
and shows the prices here.

A product code is P, a kind letter, 0, two letters, a five-digit number and a period;
the item it puts in the inventory is T and the same five digits, so PU0HT10003D007 is
seven days of T10003 (plus room host). Periods: Dnnn days, Hnnn hours, Cnnn uses; D000
and U000 never run out. The two letters say what the original asked for it: HT is 한코인
(Hangame's coins, bought with money), TT is TP, FT is given free. Here everything is sold
for TP, at the original's number.
"""
from dataclasses import dataclass, replace

from ..config import RATINGS
from .missions import MISSION_OF, MISSIONS

# The shop's tabs, each a board of product groups: room-host tickets and clubs, items
# for the game, emblems and titles.
TICKETS, SKILLS, DECORATIONS = "BDT001", "BDT002", "BDT003"

# Product groups: code -> (tab, {period: TP}).
GROUPS = {
    "PM0HT10002": (TICKETS, {"D030": 5500}),                             # Free Club
    "PM0HT10001": (TICKETS, {"D030": 9900}),                             # Royal Club
    "PP0HT10006": (TICKETS, {"D030": 19800}),                            # Super Pack
    "PU0HT10003": (TICKETS, {"D001": 1500, "D007": 3500, "D030": 7000}), # plus room host
    "PU0TT10014": (TICKETS, {"D001": 400, "D007": 2000}),                # room host
    "PF0HT10004": (SKILLS, {"D003": 250, "D007": 750, "D030": 1750}),    # unlimited hold
    "PF0HT10005": (SKILLS, {"D003": 150, "D007": 350, "D030": 750}),     # next
    "PF0HT10008": (SKILLS, {"D001": 500}),                               # private room
    "PF0HT10007": (SKILLS, {"D001": 4000}),                              # ladder
    "PF0HT10020": (SKILLS, {"C001": 4800}),                              # nickname change
    "PF0HT10021": (SKILLS, {"H003": 100, "H006": 300, "H024": 500}),     # rating time, hours
    "PF0HT10022": (SKILLS, {"D001": 500, "D007": 1000, "D030": 4000}),   # rating time, days
    "PF0TT10015": (SKILLS, {"C001": 300}),                               # Happy Cube hammer
    "PF0HT10017": (SKILLS, {"C001": 3000}),                              # rating +1000
    "PF0HT10018": (SKILLS, {"C001": 5000}),                              # rating +2000
    "PF0HT10019": (SKILLS, {"C001": 3000}),                              # rating reset
    "PF0HT10016": (SKILLS, {"C001": 4000}),                              # record eraser
    "PI0TT90002": (DECORATIONS, {"U000": 1000}),                         # four emblem slots
    "PI0TT90003": (DECORATIONS, {"U000": 1000}),                         # four title slots
}
# Emblems (2xxxx) and titles (3xxxx), sold as PD0TT<number>: number -> (name, period,
# TP). The emblem and title lists show the names (an emblem's picture is the client's).
DECORATION_NAMES: dict[str, str] = {}
for number, (name, period, price) in {
    20014: ("2009신인상수상자", "U000", 200), 20015: ("모드탐험가", "U000", 200),
    20016: ("콤보귀신", "U000", 200), 20017: ("콤보로먹고사는", "U000", 200),
    20018: ("T스핀의 달인", "U000", 200), 20019: ("1만승기록보유고객님", "U000", 200),
    20020: ("테트쫌했다.1000승", "U000", 200), 20021: ("테트범생이군", "U000", 200),
    20022: ("테트범생인걸", "U000", 200), 20023: ("섹시녀", "D030", 200),
    20024: ("섹시남", "D030", 200), 20025: ("깜찍녀", "D030", 200),
    20026: ("깜찍남", "D030", 200), 20028: ("스마트걸", "D030", 200),
    20029: ("카우보이", "D030", 200), 20030: ("프리티걸", "D030", 200),
    20031: ("프리티보이", "D030", 200), 20032: ("티맨", "D030", 200),
    20036: ("포포리", "U000", 200), 20037: ("이몽룡", "D030", 200),
    20038: ("성춘향", "D030", 200), 20039: ("황금동전", "D007", 200),
    20040: ("슬롯플러스", "D007", 200), 20041: ("주사위", "D007", 200),
    20046: ("우울모드", "D030", 200), 20047: ("쉼표G", "D030", 200),
    20048: ("내일은축구왕", "D030", 200), 20049: ("태극기", "D000", 200),
    20050: ("so HOT!", "D030", 200), 20051: ("T-Spin 달인", "D030", 200),
    20052: ("하트", "D000", 200), 20053: ("테트챔피온", "D000", 200),
    20054: ("칠전팔기", "D030", 200), 20055: ("일반 개근상", "D030", 200),
    20056: ("특수 개근상", "D030", 200), 20058: ("BOOK", "D030", 200),
    20059: ("커피 한잔의 여유", "D030", 200), 20060: ("가나다", "D030", 200),
    20062: ("골목대장", "D000", 200), 20063: ("인기쟁이", "D000", 200),
    20064: ("마당발", "D000", 200), 20065: ("슈퍼스타", "D000", 200),
    30001: ("2009신인상수상자", "U000", 100), 30002: ("모드탐험가", "U000", 100),
    30003: ("콤보귀신", "U000", 100), 30004: ("콤보로먹고사는", "U000", 100),
    30005: ("콤보쫌하는", "U000", 100), 30006: ("T스핀의 달인", "U000", 100),
    30007: ("1만승기록보유고객님", "U000", 100), 30008: ("테트쫌했다.1000승", "U000", 100),
    30009: ("테트범생이군", "U000", 100), 30010: ("테트범생인걸", "U000", 100),
    30011: ("솔로인지10년", "D030", 100), 30012: ("솔로천국커플지옥", "D030", 100),
    30014: ("꽃미남", "D030", 100), 30015: ("꽃미녀", "D030", 100),
    30016: ("완소볼매", "D030", 100), 30017: ("남성인권보장위원회", "D030", 100),
    30018: ("신년엔로또맞을", "D030", 100), 30019: ("오프라인", "D030", 100),
    30020: ("자리비움", "D030", 100), 30021: ("공부의 신", "D030", 100),
    30022: ("엣지 있는", "D030", 100), 30023: ("간지 좀 흐르는", "D030", 100),
    30024: ("새해복많이받으세요", "D030", 100), 30025: ("새뱃돈으로 차를 산", "D030", 100),
    30049: ("쿨하지못해미안해", "D030", 100), 30050: ("so cool", "D030", 100),
    30051: ("대한민국4강기원", "D030", 100), 30052: ("난! NY스타일", "D030", 100),
    30053: ("Republic of Korea", "D100", 100), 30054: ("노맵이 좋아", "D030", 100),
    30055: ("무조건 아템전!", "D030", 100), 30056: ("절대신", "D030", 100),
    30057: ("모태평민", "D030", 99), 30058: ("다음판에잘할게", "D030", 99),
    30059: ("테트잉여인증", "D030", 99), 30060: ("마음만은절대신", "D030", 99),
    30061: ("가을남자", "D030", 100), 30062: ("따라올테면따라와봐", "D030", 100),
    30063: ("너를원해", "D030", 100), 30064: ("실패를 모르는 자", "D030", 100),
    30065: ("출석의 달인", "D030", 100), 30066: ("난 테트만했어", "D030", 100),
    30067: ("SDF쇼퍼홀릭", "D000", 200), 30068: ("SDF모범생", "D000", 200),
    30069: ("SDF환경운동가", "D000", 200), 30070: ("슈퍼스타 TETRIS", "D030", 100),
    30071: ("매너 방장", "D030", 100), 30072: ("매너 플레이", "D030", 100),
    30073: ("테트가좋아", "D030", 200), 30074: ("골목대장", "D000", 200),
    30075: ("인기쟁이", "D000", 200), 30076: ("마당발", "D000", 200),
    30077: ("슈퍼스타", "D000", 200),
}.items():
    GROUPS[f"PD0TT{number}"] = (DECORATIONS, {period: price})
    DECORATION_NAMES[f"T{number}"] = name

# Clubs and packs, by number: their items for the period, and TP back.
PACKAGES = {
    "10002": (("T10003",), 1000),
    "10001": (("T10003", "T10004", "T10005"), 1500),
    "10006": (("T10006", "T10004", "T10005", "T10007"), 2000),
}

# What a Happy Cube (해피큐브) may hold: the catalog's free products, each with the price of
# the same thing in the shop. The dearer, the rarer: a prize's chance goes by 1/price, a
# rule of this server's, since the original's odds are not known.
PRIZES = {
    "PF0FT10004": {"D001": 100, "D003": 250, "D007": 750, "D030": 1750},     # unlimited hold
    "PF0FT10005": {"D001": 60, "D003": 150, "D007": 350, "D030": 750},       # next
    "PF0FT10008": {"D001": 500},                                             # private room
    "PF0FT10007": {"D001": 4000},                                            # ladder
    "PU0FT10014": {"D001": 400, "D007": 2000},                               # room host
    "PU0FT10003": {"D001": 1500, "D007": 3500, "D015": 5000, "D030": 7000},  # plus room host
    "PP0FT10006": {"D030": 19800},                                           # Super Pack
    "PF0FT10015": {"C001": 300},                                             # Happy Cube hammer
    "PF0FT10016": {"C001": 4000},                                            # record eraser
    "PF0FT10017": {"C001": 3000},                                            # rating +1000
    "PF0FT10018": {"C001": 5000},                                            # rating +2000
    "PF0FT10019": {"C001": 3000},                                            # rating reset
    "PF0FT10021": {"H003": 100, "H006": 300, "H024": 500},                   # rating time, hours
    "PF0FT10022": {"D001": 500, "D007": 1000, "D030": 4000},                 # rating time, days
}


@dataclass(frozen=True)
class Product:
    code: str
    group: str
    period: str
    price: int

    @property
    def items(self) -> tuple[str, ...]:
        number = self.group[5:]
        return PACKAGES[number][0] if number in PACKAGES else ("T" + number,)

    @property
    def bonus(self) -> int:
        number = self.group[5:]
        return PACKAGES[number][1] if number in PACKAGES else 0

    @property
    def gift(self) -> bool:
        """Whether the shop offers it as a gift too. The client's gift window counts in
        한코인, so what the original sold for TP (TT) was not; nor, here, are the clubs."""
        return self.group[3:5] == "HT" and self.group[1] != "M"

    @property
    def seconds(self) -> float | None:
        """How long the product lasts; None for permanent items and items with uses."""
        unit, n = self.period[0], int(self.period[1:])
        if unit in "DU" and n:
            return n * 86400.0
        return n * 3600.0 if unit == "H" else None


PRODUCTS = {group + period: Product(group + period, group, period, price)
            for group, (_, prices) in GROUPS.items() for period, price in prices.items()}
FREE = {group + period: Product(group + period, group, period, price)
        for group, prices in PRIZES.items() for period, price in prices.items()}

# Items that act once, when bought, instead of going into the inventory (the client's
# product descriptions): 내공 +1000 and +2000, 내공 back to zero (내공초기화), the record
# cleared (전적지우개). The best grade stays.
INSTANT = {
    "T10017": lambda r: replace(r, rating=r.rating + 1000),
    "T10018": lambda r: replace(r, rating=r.rating + 2000),
    "T10019": lambda r: replace(r, rating=RATINGS[0]),
    "T10016": lambda r: replace(r, wins=0, losses=0, streak=0, best_streak=0, max_combo=0,
                                speed=0.0, attack_speed=0.0, measured=0),
}
# Items for some players only: the test on a player's record. The client tests the same
# before it asks and says why not (Tet4.exe 0x00543D20).
LIMITS = {
    **dict.fromkeys(("T10017", "T10018", "T30060"), lambda r: r.grade <= 21),   # up to 마왕
    **dict.fromkeys(("T10021", "T10022"), lambda r: r.grade < 16),              # below 초인
    **dict.fromkeys(("T20053", "T30056"), lambda r: r.grade == 25),             # 절대신
    "T20054": lambda r: r.losses >= 100,
    **{item: MISSIONS[number].done for item, number in MISSION_OF.items()},
}
