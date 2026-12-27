"""내공, grades and records: the client's grade table, the 내공 that players exchange and
what each grade's rule makes of it, bonuses and limits, streaks, the reward for new
grades, the day's TP, the average speeds; and the record kept with the wallet in the
database, also in one from before records or with another version's fields."""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tet4server.config import DAILY_POINTS, GRADE_REWARD, LEAVE_LOSS, RATINGS
from tet4server.domain.game import Play
from tet4server.domain.rating import (GRADES, NAMES, Record, change, exchange, finish, grade,
                                      today)
from tet4server.domain.shop import Shop
from tet4server.storage import Database

# Two games of six on the original server, from a recording of its 천상 arena: each
# player's 내공 before and what the board showed for it, in finishing order, and the
# 내공 of the room's host, whose super room host adds half to what it gains.
RECORDED = [
    ([(74933, 58), (74050, 37), (79234, 13), (78359, -13), (78163, -35), (76661, -56)], 79234),
    ([(74991, 58), (79247, 46), (78128, 9), (76605, -10), (74087, -30), (78346, -58)], 79247),
]


# Games of a super room in its practice arena, from another recording: everybody starts at
# 1400 there and pays in every grade. The seats that won and lost each game, and what the
# recording shows of the six seats' 내공 after some; seat 1 is the host.
PRACTICE = [
    ((2, 3), (1, 4), None), ((2, 3, 6), (1, 4, 5), None), ((2, 3, 6), (1, 4, 5), None),
    ((2, 5, 6), (1, 3, 4), (1264, 1536, 1470, 1264, 1367, 1499)),
    ((2, 5, 6), (1, 3, 4), None),
    ((2, 5, 6), (1, 3, 4), (1198, 1602, 1404, 1198, 1433, 1565)),
    ((2, 5, 6), (1, 3, 4), None), ((1, 2, 6), (3, 4, 5), None),
    ((1, 2, 6), (3, 4, 5), (1263, 1701, 1305, 1099, 1400, 1664)),
]


def changes(ratings: list[int]) -> list[int]:
    """The 내공 a game brings each player, given in finishing order."""
    sides = {place: [rating] for place, rating in enumerate(ratings, 1)}
    return [change(rating, place, sides) for place, rating in enumerate(ratings, 1)]


class GradeTest(unittest.TestCase):
    def test_the_clients_table(self):
        self.assertEqual(len(GRADES), 26)
        self.assertEqual([grade(r) for r in (0, 999, 1000, 3499, 3500, 79999, 80000,
                                             RATINGS[1])],
                         [0, 0, 1, 1, 2, 24, 25, 25])
        self.assertEqual(NAMES[grade(11600)].decode("cp949"), "중수(중)")


class ChangeTest(unittest.TestCase):
    def test_the_recorded_games(self):
        for game, host in RECORDED:
            ratings = [rating for rating, _ in game]
            shown = [gain + (gain // 2 if rating == host and gain > 0 else 0)
                     for rating, gain in zip(ratings, changes(ratings))]
            self.assertEqual(shown, [gain for _, gain in game])

    def test_the_recorded_practice(self):
        ratings = dict.fromkeys(range(1, 7), 1400)
        for winners, losers, shown in PRACTICE:
            won, lost = [[ratings[seat] for seat in side] for side in (winners, losers)]
            rivals = len(won) + len(lost) - 1
            for seat, its in zip(winners, won):
                gain = exchange([other - its for other in lost], rivals)
                ratings[seat] += gain + (gain // 2 if seat == 1 else 0)
            for seat, its in zip(losers, lost):
                ratings[seat] -= exchange([its - other for other in won], rivals)
            if shown:
                self.assertEqual(tuple(ratings.values()), shown)

    def test_each_grade_has_its_rule(self):
        self.assertEqual(changes([0] * 6), [132, 110, 88, 66, 44, 22])          # all gain
        self.assertEqual(changes([40_000] * 6), [55, 44, 33, 22, 11, -55])      # but the last
        self.assertEqual(changes([75_000] * 6), [55, 33, 11, -11, -33, -55])    # as recorded
        self.assertEqual([changes([low] * 2) for low in (0, 40_000, 75_000)],
                         [[44, 22], [56, -56], [56, -56]])

    def test_teams_gain_and_lose_together(self):
        for rating, won, lost in ((0, 88, 22), (75_000, 33, -33)):
            sides = {1: [rating] * 3, 2: [rating] * 3}
            self.assertEqual([change(rating, place, sides) for place in sides], [won, lost])

    def test_a_far_better_player_wins_little_but_something(self):
        self.assertEqual(changes([200_000, 70_000])[0], 1)

    def test_leaving_during_a_game(self):
        for rating, loss in ((0, 0), (40_000, 56), (75_000, 56)):
            self.assertEqual(change(rating, 2, {1: [rating], 2: [rating]}, left=True),
                             -loss - LEAVE_LOSS)


class FinishTest(unittest.TestCase):
    def test_bonuses_and_limits(self):
        won = finish(Record(), won=True, gain=44, bonus=22, tp=30, play=Play())
        self.assertEqual((won.after.rating, won.bonus, won.after.wins), (66, 22, 1))
        lost = finish(Record(rating=20), won=False, gain=-50, bonus=0, tp=0, play=None)
        self.assertEqual((lost.after.rating, lost.after.losses), (RATINGS[0], 1))
        top = finish(Record(rating=RATINGS[1]), won=True, gain=44, bonus=0, tp=30, play=Play())
        self.assertEqual(top.after.rating, RATINGS[1])

    def test_streaks_and_grades(self):
        record = Record(rating=970, streak=2, best_streak=2)
        result = finish(record, won=True, gain=44, bonus=0, tp=30, play=Play(max_combo=3))
        after = result.after
        self.assertEqual((after.rating, after.grade, after.best_grade, result.reward),
                         (1014, 1, 1, GRADE_REWARD))
        self.assertEqual((after.wins, after.streak, after.best_streak), (1, 3, 3))
        later = finish(after, won=False, gain=22, bonus=0, tp=20, play=Play(max_combo=1))
        self.assertEqual((later.after.streak, later.after.best_streak, later.reward,
                          later.after.plays, later.after.max_combo), (0, 3, 0, 2, 3))

    def test_average_speeds(self):
        def play(record: Record, speed: float, attack_speed: float, measured=True) -> Record:
            return finish(record, won=True, gain=0, bonus=0, tp=0, measured=measured,
                          play=Play(speed=speed, attack_speed=attack_speed)).after

        record = play(play(Record(), 40.0, 10.0), 60.0, 20.0)
        record = play(record, 999.0, 999.0, measured=False)
        self.assertEqual((record.speed, record.attack_speed, record.measured), (50.0, 15.0, 2))
        # From the tenth game on 공속 moves by a tenth or so, 평속 from the hundredth.
        record = play(Record(speed=50.0, attack_speed=11.0, measured=200), 151.0, 22.0)
        self.assertEqual((record.speed, record.attack_speed), (51.0, 12.0))

    def test_the_days_tp(self):
        def play(record: Record) -> tuple[int, int]:
            result = finish(record, won=True, gain=44, bonus=0, tp=30, play=Play())
            return result.tp, result.after.today_tp

        self.assertEqual(play(Record(day=today(), today_tp=5)), (30, 35))
        # The last game before the limit fills the day; the games after it pay 1.
        self.assertEqual(play(Record(day=today(), today_tp=DAILY_POINTS - 10)),
                         (10, DAILY_POINTS))
        self.assertEqual(play(Record(day=today(), today_tp=DAILY_POINTS)),
                         (1, DAILY_POINTS + 1))
        self.assertEqual(play(Record(day="yesterday", today_tp=DAILY_POINTS)), (30, 30))


class KeptTest(unittest.TestCase):
    def test_records_are_kept_with_the_wallet(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tet4.db"
            old = sqlite3.connect(path)          # a database from before records
            old.execute("CREATE TABLE wallets (name TEXT PRIMARY KEY, points INTEGER NOT NULL,"
                        " items TEXT NOT NULL, title TEXT NOT NULL, emblem TEXT NOT NULL)")
            old.execute("INSERT INTO wallets VALUES ('alice', 77, '[]', '', '')")
            old.commit()
            old.close()

            async def play() -> tuple:
                db = Database(path)
                shop = Shop(db)
                await shop.load(b"alice")
                self.assertEqual(shop.wallet(b"alice").record, Record())
                result, before, after = await shop.finish_game(
                    b"alice", lambda record: finish(record, True, 44, 0, 30, Play()))
                db.close()
                return result, before, after

            result, before, after = asyncio.run(play())
            self.assertEqual((before, after, result.after.wins), (77, 107, 1))
            db = Database(path)
            self.addCleanup(db.close)
            shop = Shop(db)
            asyncio.run(shop.load(b"alice"))
            self.assertEqual(shop.wallet(b"alice").record, result.after)

    def test_a_record_with_another_versions_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tet4.db"
            Database(path).close()
            old = sqlite3.connect(path)
            old.execute("INSERT INTO wallets (name, points, items, title, emblem, record)"
                        " VALUES ('alice', 77, '[]', '', '', ?)",
                        (json.dumps({"rating": 1100, "wins": 3, "pieces": 60, "seconds": 9.5}),))
            old.commit()
            old.close()
            db = Database(path)
            self.addCleanup(db.close)
            shop = Shop(db)
            asyncio.run(shop.load(b"alice"))
            self.assertEqual(shop.wallet(b"alice").record, Record(rating=1100, wins=3))


if __name__ == "__main__":
    unittest.main()
