"""내공, the rating of multiplayer games, and the grades (등급) it stands for."""
from bisect import bisect_right

from ..settings import LEAVE_LOSS, PLACE_RATING

GRADES = [                  # and the lowest 내공 of each
    ("초보", 0), ("평민(하)", 1000), ("평민(중)", 3500), ("평민(상)", 6000),
    ("중수(하)", 8700), ("중수(중)", 11600), ("중수(상)", 14800),
    ("고수(하)", 18300), ("고수(중)", 22000), ("고수(상)", 26000),
    ("영웅(하)", 30000), ("영웅(중)", 32000), ("영웅(상)", 35400),
    ("지존(하)", 39000), ("지존(중)", 42800), ("지존(상)", 47200),
    ("초인(하)", 52200), ("초인(중)", 57600), ("초인(상)", 63500),
    ("패왕", 70000), ("제왕", 71000), ("마왕", 72000),
    ("초급신", 73000), ("중급신", 74000), ("상급신", 76000), ("절대신", 80000),
]
NAMES = [name for name, _ in GRADES]
LOWEST = [rating for _, rating in GRADES]
HIGHEST = 299_999
HERO, SUPERMAN, KING, DEMON, GOD = map(
    NAMES.index, ("영웅(하)", "초인(하)", "패왕", "마왕", "절대신"))


def grade(rating: int) -> int:
    return bisect_right(LOWEST, rating) - 1


def change(rating: int, place: int, sides: dict[int, list[int]], left: bool) -> int:
    """The 내공 that a game brings a player: `sides` has everyone's 내공, by place."""
    rivals = sum(map(len, sides.values())) - 1

    def exchange(leads: list[int]) -> int:
        """What passes between the player and another side, by how much more 내공 than the
        winner the loser had. (Read off two recordings of the original.)"""
        return max(round(sum(55.6 + lead / 912 for lead in leads) / rivals), 1)

    won = sum(exchange([other - rating for other in side])
              for its, side in sides.items() if its > place)
    lost = sum(exchange([rating - other for other in side])
               for its, side in sides.items() if its < place)
    if grade(rating) >= KING:           # every game gives and takes
        total = won - lost
    elif grade(rating) >= HERO:         # only the last place loses
        total = won or -lost
    else:                               # nobody loses
        total = PLACE_RATING * (1 + sum(len(side) for its, side in sides.items() if its > place))
    return min(total, 0) - LEAVE_LOSS if left else total
