"""The missions (미션): who accomplished one may buy its emblem and its title.

The original kept its list on the server. These are the missions whose goal the client
tells, as their emblems read 10 COMBO, 13 COMBO, 1000 WIN and 10000 WIN; they are worded
like the list on the client's own picture of its mission window.
"""
from dataclasses import dataclass

from .rating import Record


@dataclass(frozen=True)
class Mission:
    text: str
    stars: int              # how hard it is, of three
    field: str              # what it counts of a player's record,
    unit: str               # in what,
    goal: int               # and how much of it accomplishes it
    emblem: str             # the items it opens in the shop
    title: str

    def done(self, record: Record) -> bool:
        return getattr(record, self.field) >= self.goal

    def progress(self, record: Record) -> str:
        return f"{getattr(record, self.field)}{self.unit}"


MISSIONS = dict(enumerate([
    Mission("최다 콤보 10 이상 달성하기", 2, "max_combo", "콤보", 10, "T20017", "T30004"),
    Mission("최다 콤보 13 이상 달성하기", 3, "max_combo", "콤보", 13, "T20016", "T30003"),
    Mission("누적 승수 1000승 달성하기", 2, "wins", "승", 1_000, "T20020", "T30008"),
    Mission("누적 승수 10000승 달성하기", 3, "wins", "승", 10_000, "T20019", "T30007"),
], 1))
MISSION_OF = {item: number for number, mission in MISSIONS.items()
              for item in (mission.emblem, mission.title)}


def accomplished(before: Record, after: Record) -> list[int]:
    """The missions that a game accomplished."""
    return [number for number, mission in MISSIONS.items()
            if mission.done(after) and not mission.done(before)]
