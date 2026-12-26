"""내공, the multiplayer rating, its grades (등급) and a player's record (전적).

In a game every two players exchange 내공: the one placed behind pays the one placed
ahead. What of it a player gains and loses depends on its grade, the band of the client's
own table (Tet4.exe 0x00643838) that its 내공 falls in. The client is sent both: it draws
medals and names by the grade, and the progress bars from the 내공 within the grade's band.
"""
import time
from bisect import bisect_right
from dataclasses import dataclass, replace

from ..config import DAILY_POINTS, GRADE_REWARD, LEAVE_LOSS, RATINGS

# (name, lowest 내공), by grade index.
GRADES = (
    ("초보", 0), ("평민(하)", 1000), ("평민(중)", 3500), ("평민(상)", 6000),
    ("중수(하)", 8700), ("중수(중)", 11600), ("중수(상)", 14800),
    ("고수(하)", 18300), ("고수(중)", 22000), ("고수(상)", 26000),
    ("영웅(하)", 30000), ("영웅(중)", 32000), ("영웅(상)", 35400),
    ("지존(하)", 39000), ("지존(중)", 42800), ("지존(상)", 47200),
    ("초인(하)", 52200), ("초인(중)", 57600), ("초인(상)", 63500),
    ("패왕", 70000), ("제왕", 71000), ("마왕", 72000),
    ("초급신", 73000), ("중급신", 74000), ("상급신", 76000), ("절대신", 80000),
)
_LOWEST = [low for _, low in GRADES]
NAMES = [name.encode("cp949") for name, _ in GRADES]
HERO, OVERLORD = 10, 19     # the first grades with losses: 영웅(하), 패왕


def grade(rating: int) -> int:
    """The grade index of a 내공."""
    return bisect_right(_LOWEST, rating) - 1


def today() -> str:
    return time.strftime("%Y-%m-%d")


@dataclass(frozen=True)
class Record:
    """A player's multiplayer record."""
    rating: int = RATINGS[0]
    wins: int = 0
    losses: int = 0
    streak: int = 0            # games won in a row now
    best_streak: int = 0
    best_grade: int = 0
    day: str = ""              # the last day played: the TP its games earned and the
    today_tp: int = 0          # rooms created that day
    today_rooms: int = 0
    max_combo: int = 0
    speed: float = 0.0         # lines cleared a minute (평속) and lines sent a minute
    attack_speed: float = 0.0  # (공속), on average in the last games that measure them
    measured: int = 0          # how many games those are

    def on(self, day: str) -> "Record":
        """The record on `day`, today: a new day counts from zero."""
        return self if self.day == day else replace(self, day=day, today_tp=0, today_rooms=0)

    @property
    def plays(self) -> int:
        return self.wins + self.losses

    @property
    def grade(self) -> int:
        return grade(self.rating)


def exchange(winner: int, loser: int) -> int:
    """The 내공 that the lower placed of two players, the loser, pays the winner: 11 between
    equals, and one more or less for every 5200 that the loser had more or less (measured
    in two games of the original, PROTOCOL.md 10.4), but at least 1."""
    return max((182_000 + 3 * (loser - winner)) // 15_600, 1)


def change(rating: int, ahead: list[int], behind: list[int], left: bool = False) -> int:
    """The 내공 a game brings a player with this 내공, from that of the players placed ahead
    of it and behind it, by the rule the client's notice gives for its grade: 초보 to 고수
    gain at every place, 영웅 to 초인 lose only in the last place, and from 패왕 on every
    game both gives and takes. Who left during the game gains nothing and loses more."""
    gain = sum(exchange(rating, other) for other in behind)
    loss = sum(exchange(other, rating) for other in ahead)
    if grade(rating) >= OVERLORD:
        total = gain - loss
    elif grade(rating) >= HERO:
        total = gain or -loss
    else:
        total = 2 * (gain + exchange(0, 0))
    return min(total, 0) - LEAVE_LOSS if left else total


def _average(mean: float, value: float, games: int, most: int) -> float:
    """The mean of `games` games, counted as `most` at most, with one more value."""
    games = min(games, most)
    return (mean * games + value) / (games + 1)


@dataclass(frozen=True)
class Result:
    """What one game did to a player's record."""
    before: Record
    after: Record
    bonus: int = 0            # the part of the 내공 change that bonuses added
    tp: int = 0               # TP for the place
    reward: int = 0           # TP for a grade reached for the first time


def finish(record: Record, won: bool, gain: int, bonus: int, tp: int, play,
           measured: bool = False) -> Result:
    """A finished game's effect on a record: the 내공 it brought with the bonus on it, the
    win or loss and streaks, the best grade with its reward, `tp` as far as the day's
    goal allows (then 1 a game), and the game's statistics (`play`, a game.Play, or None
    for who left), with the speeds in the averages if the game measures them."""
    record = record.on(today())
    rating = min(max(record.rating + gain + bonus, RATINGS[0]), RATINGS[1])
    streak = record.streak + 1 if won else 0
    best_grade = max(record.best_grade, grade(rating))
    tp = min(tp, max(DAILY_POINTS - record.today_tp, 1))
    after = replace(record, rating=rating, wins=record.wins + won,
                    losses=record.losses + (not won), streak=streak,
                    best_streak=max(record.best_streak, streak), best_grade=best_grade,
                    today_tp=record.today_tp + tp)
    if play is not None:
        after = replace(after, max_combo=max(record.max_combo, play.max_combo))
    if measured:
        after = replace(after, measured=record.measured + 1,
                        speed=_average(record.speed, play.speed, record.measured, 100),
                        attack_speed=_average(record.attack_speed, play.attack_speed,
                                              record.measured, 10))
    return Result(record, after, bonus, tp, GRADE_REWARD * (best_grade - record.best_grade))
