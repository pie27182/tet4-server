"""내공, the multiplayer rating, its grades (등급) and a player's record (전적).

Players gain 내공 for every player they finish ahead of and lose some for every player
they finish behind; bonuses multiply what they gain. The grade is the band of the
client's own table (Tet4.exe 0x00643838) that the 내공 falls in. The client is sent both:
it draws medals and names by the grade, and the progress bars from the 내공 within the
grade's band.
"""
import time
from bisect import bisect_right
from dataclasses import dataclass, replace

from ..config import DAILY_POINTS, GRADE_REWARD, LOSS_RATING, RATINGS, WIN_RATING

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
    streak: int = 0           # games won in a row now
    best_streak: int = 0
    best_grade: int = 0
    day: str = ""             # the last day played: the TP its games earned and the
    today_tp: int = 0         # rooms created that day
    today_rooms: int = 0
    max_combo: int = 0
    pieces: int = 0           # in all games: pieces placed, garbage lines sent, seconds
    attack: int = 0
    seconds: float = 0.0

    def on(self, day: str) -> "Record":
        """The record on `day`, today: a new day counts from zero."""
        return self if self.day == day else replace(self, day=day, today_tp=0, today_rooms=0)

    @property
    def plays(self) -> int:
        return self.wins + self.losses

    @property
    def grade(self) -> int:
        return grade(self.rating)

    @property
    def speed(self) -> float:
        """Pieces placed a second in all games (평속)."""
        return self.pieces / self.seconds if self.seconds else 0.0

    @property
    def attack_speed(self) -> float:
        """Garbage lines sent a second in all games (공속)."""
        return self.attack / self.seconds if self.seconds else 0.0


def placement(players: int, rank: int) -> int:
    """The 내공 a finishing place is worth, before bonuses."""
    return WIN_RATING * (players - rank) - LOSS_RATING * (rank - 1)


@dataclass(frozen=True)
class Result:
    """What one game did to a player's record."""
    before: Record
    after: Record
    bonus: int = 0            # the part of the 내공 change that bonuses added
    tp: int = 0               # TP for the place
    reward: int = 0           # TP for a grade reached for the first time


def finish(record: Record, players: int, rank: int, bonus_percent: int, tp: int,
           play) -> Result:
    """A finished game's effect on a record: the 내공 for the place (a gain raised by
    `bonus_percent`), the win or loss and streaks, the best grade with its reward, `tp`
    as far as the day's limit allows, and the game's statistics (`play`, a room.Play)."""
    record = record.on(today())
    change = placement(players, rank)
    bonus = change * bonus_percent // 100 if change > 0 else 0
    rating = min(max(record.rating + change + bonus, RATINGS[0]), RATINGS[1])
    won = rank == 1
    streak = record.streak + 1 if won else 0
    best_grade = max(record.best_grade, grade(rating))
    reward = GRADE_REWARD * (best_grade - record.best_grade)
    tp = min(tp, max(DAILY_POINTS - record.today_tp, 1))
    after = replace(record, rating=rating, wins=record.wins + won,
                    losses=record.losses + (not won), streak=streak,
                    best_streak=max(record.best_streak, streak), best_grade=best_grade,
                    today_tp=record.today_tp + tp, max_combo=max(record.max_combo, play.combo),
                    pieces=record.pieces + play.pieces, attack=record.attack + play.attack,
                    seconds=record.seconds + play.seconds)
    return Result(record, after, bonus, tp, reward)
