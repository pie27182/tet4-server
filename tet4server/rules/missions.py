"""The missions (미션) that open an emblem and a title in the shop: those of the original whose
goal its emblems tell."""
from typing import NamedTuple


class Mission(NamedTuple):
    text: str
    stars: int                  # of three
    counts: str                 # the field of a Record that has to reach the goal
    unit: str
    goal: int
    emblem: str
    title: str

    def done(self, record) -> bool:
        return getattr(record, self.counts) >= self.goal

    def progress(self, record) -> str:
        return f"{getattr(record, self.counts)}{self.unit}"


MISSIONS = {
    1: Mission("최다 콤보 10 이상 달성하기", 2, "max_combo", "콤보", 10, "T20017", "T30004"),
    2: Mission("최다 콤보 13 이상 달성하기", 3, "max_combo", "콤보", 13, "T20016", "T30003"),
    3: Mission("누적 승수 1000승 달성하기", 2, "wins", "승", 1000, "T20020", "T30008"),
    4: Mission("누적 승수 10000승 달성하기", 3, "wins", "승", 10000, "T20019", "T30007"),
}
MISSION_OF = {item: number for number, mission in MISSIONS.items()
              for item in (mission.emblem, mission.title)}
