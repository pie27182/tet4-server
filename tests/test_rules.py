"""The rules by themselves: 내공, places, what a game brings, the shop's products."""
import tempfile
import time
import unittest
from collections import defaultdict
from pathlib import Path
from unittest import mock

from tet4server.database import Database
from tet4server.rules import match
from tet4server.rules.goods import CUBE, EMBLEM, PRODUCTS, TITLE
from tet4server.rules.lobby import Lobby, Player
from tet4server.rules.match import Figures, Match, Mode
from tet4server.rules.missions import MISSIONS
from tet4server.rules.profile import FOR_EVER, Item, Profile, Record, Refused
from tet4server.rules.rating import GRADES, change, grade
from tet4server.settings import DAILY_POINTS, DAY_STARTS, GRADE_REWARD, LEAVE_LOSS, START_POINTS

# Two games of six on the original server, from a recording: each player's 내공 and what the
# result board showed for it, the winner first; and the 내공 of the host, whose super room added
# half to its gain.
RECORDED = [
    ([(74933, 58), (74050, 37), (79234, 13), (78359, -13), (78163, -35), (76661, -56)], 79234),
    ([(74991, 58), (79247, 46), (78128, 9), (76605, -10), (74087, -30), (78346, -58)], 79247),
]


def changes(ratings: list[int]) -> list[int]:
    sides = {place: [rating] for place, rating in enumerate(ratings, 1)}
    return [change(rating, place, sides, left=False) for place, rating in enumerate(ratings, 1)]


class RatingTest(unittest.TestCase):
    def test_the_grades(self):
        self.assertEqual([grade(rating) for rating in (0, 999, 1000, 3500, 79999, 80000, 1_308_461)],
                         [0, 0, 1, 2, 24, 25, 25])
        self.assertEqual(GRADES[grade(11600)][0], "중수(중)")

    def test_the_recorded_games(self):
        for game, host in RECORDED:
            ratings = [rating for rating, _ in game]
            self.assertEqual([gain + (gain // 2 if rating == host and gain > 0 else 0)
                              for rating, gain in zip(ratings, changes(ratings))],
                             [gain for _, gain in game])

    def test_each_grade_has_its_rule(self):
        self.assertEqual(changes([0] * 6), [30, 25, 20, 15, 10, 5])             # all win
        self.assertEqual(changes([40_000] * 6), [55, 44, 33, 22, 11, -55])      # the last loses
        self.assertEqual(changes([75_000] * 6), [55, 33, 11, -11, -33, -55])    # half of them do
        self.assertEqual(changes([200_000, 70_000])[0], 1)                      # never nothing
        for rating, won, lost in ((0, 20, 5), (75_000, 33, -33)):              # teams
            sides = {1: [rating] * 3, 2: [rating] * 3}
            self.assertEqual([change(rating, place, sides, False) for place in sides], [won, lost])

    def test_leaving(self):
        for rating, loss in ((0, 0), (40_000, 56), (75_000, 56)):
            self.assertEqual(change(rating, 2, {1: [rating], 2: [rating]}, left=True),
                             -loss - LEAVE_LOSS)


@mock.patch.object(match, "SHORTEST_GAME", 0)
class MatchTest(unittest.TestCase):
    def setUp(self):
        self.lobby = Lobby(1, Database())
        self.addCleanup(self.lobby.database.db.close)

    def players(self, *names: str, **profile) -> list[Player]:
        players = []
        for name in names:
            self.lobby.database.add_account(name, b"", b"", "M")
            with self.lobby.changing(name) as [own]:
                vars(own).update(profile)
            players.append(Player(name, name, "M", own))
            self.lobby.players[name] = players[-1]
        return players

    def places(self, mode: Mode, teams: list[int], out: list) -> list[int]:
        """The places of the players of these teams, who went out in this order."""
        players = [Player("", "", "M", Profile()) for _ in teams]
        game = Match(mode, dict(zip(players, teams)), players[0])
        for index, figures in out:
            game.drop(players[index], figures)
        places = game.places()
        return [places[player] for player in players]

    def test_places(self):
        lost = Figures()
        # The last one in wins; one who leaves is out like the others.
        self.assertEqual(self.places(Mode.ITEMS, [0, 0, 0], [(1, lost), (0, None), (2, lost)]),
                         [2, 3, 1])
        self.assertEqual(self.places(Mode.ITEMS, [0, 0, 0], [(1, lost)]), [2, 3, 1])
        # A team has the place of its last player.
        self.assertEqual(self.places(Mode.NO_ITEMS, [1, 2, 1, 2],
                                     [(0, lost), (1, lost), (3, lost), (2, lost)]), [1, 2, 1, 2])
        # In a race those still in go by the blocks cleared, a team by all of its blocks.
        def ran(blocks): return Figures(still_in=True, cleared=blocks)
        self.assertEqual(self.places(Mode.RACE, [0, 0, 0, 0],
                                     [(3, lost), (0, ran(20)), (1, ran(40)), (2, ran(20))]),
                         [2, 1, 2, 3])
        self.assertEqual(self.places(Mode.RACE, [1, 1, 2, 2],
                                     [(0, ran(20)), (1, ran(25)), (2, ran(40)), (3, lost)]),
                         [1, 1, 2, 2])
        # A painting goes by the part done, then by time and skips.
        def painted(percent, time=0, skips=0):
            return Figures(percent=percent, time=time, skips=skips)
        self.assertEqual(self.places(Mode.PAINTING, [0, 0, 0, 0],
                                     [(0, painted(.5)), (1, painted(1, 9000, 1)),
                                      (2, painted(1, 9999, 0)), (3, None)]), [3, 2, 1, 4])

    def test_teams_have_to_clear_lines(self):
        def counts(mode: Mode, teams: list[int], *out: Figures | None) -> bool:
            players = [Player("", "", "M", Profile()) for _ in teams]
            game = Match(mode, dict(zip(players, teams)), players[0])
            for player, figures in zip(players, out):
                game.drop(player, figures)
            return not game.void

        two = Figures(lines=2)
        self.assertTrue(counts(Mode.ITEMS, [0, 0], two, Figures()))
        self.assertFalse(counts(Mode.ITEMS, [1, 2], two, Figures()))
        self.assertFalse(counts(Mode.ITEMS, [1, 2], two, None))
        self.assertTrue(counts(Mode.ITEMS, [1, 2], two, Figures(lines=1)))
        self.assertFalse(counts(Mode.RACE, [1, 2], two, Figures()))
        self.assertTrue(counts(Mode.RACE, [1, 2], two, Figures(cleared=1)))

    def test_booking(self):
        alice, bob, carol = players = self.players("alice", "bob", "carol")
        game = Match(Mode.NO_ITEMS, dict.fromkeys(players, 0), alice)
        self.assertEqual(game.book(self.lobby), [])
        game.drop(bob, Figures(lines=5, speed=40, attack_speed=10, max_combo=3))
        self.assertFalse(game.drop(bob, Figures()))             # only once
        self.assertEqual(game.book(self.lobby), [bob])          # its place is certain
        self.assertEqual((bob.profile.record.rating, bob.profile.record.speed,
                          bob.profile.points), (5, 40, START_POINTS + 4))
        game.drop(alice, None)
        self.assertEqual(game.book(self.lobby), [alice])
        self.assertFalse(game.over)
        game.drop(carol, Figures())
        self.assertEqual(game.book(self.lobby), [carol])
        self.assertTrue(game.over)
        self.assertEqual([(game.results[each].place, game.results[each].after.rating,
                           each.profile.record.wins, each.profile.record.losses)
                          for each in players], [(2, 0, 0, 1), (3, 5, 0, 1), (1, 15, 1, 0)])

    def test_a_race_is_booked_in_the_end(self):
        alice, bob = players = self.players("alice", "bob")
        game = Match(Mode.RACE, dict.fromkeys(players, 0), alice)
        game.drop(alice, Figures())
        self.assertEqual(game.book(self.lobby), [])
        game.drop(bob, Figures(still_in=True))
        self.assertEqual(game.book(self.lobby), [bob, alice])

    def test_bonuses(self):
        """A super room for its host, twice the 내공 won, the gold coin."""
        held = {code: Item(0, FOR_EVER) for code in ("T10006", "T10021", "T20039")}
        alice, bob = self.players("alice", "bob", items=held, emblem="T20039")
        game = Match(Mode.ITEMS, {alice: 0, bob: 0}, alice)
        game.drop(bob, Figures())
        game.drop(alice, Figures())
        game.book(self.lobby)
        won, lost = game.results[alice], game.results[bob]
        self.assertEqual((won.bonus, won.after.rating, won.points), (10, 10 * 2 + 10, 8))
        self.assertEqual((lost.bonus, lost.after.rating, lost.points), (0, 5 * 2, 6))

    def test_a_new_grade_and_a_full_day(self):
        alice, bob = self.players("alice", "bob", record=Record(rating=990), day=time.strftime(
            "%Y-%m-%d", time.localtime(time.time() - DAY_STARTS * 3600)), earned=DAILY_POINTS - 5)
        game = Match(Mode.ITEMS, {alice: 0, bob: 0}, bob)
        game.drop(bob, Figures())
        game.drop(alice, Figures())
        game.book(self.lobby)
        won = game.results[alice]
        self.assertEqual((won.after.grade, won.reward, won.points), (1, GRADE_REWARD, 5))
        self.assertEqual((alice.profile.points, alice.profile.earned),
                         (START_POINTS + GRADE_REWARD + 5, DAILY_POINTS))
        self.assertEqual(alice.profile.earn(20), 1)


class ProfileTest(unittest.TestCase):
    def have(self, profile: Profile, *codes: str) -> Profile:
        for code in codes:
            profile.add(PRODUCTS[code])
        return profile

    def test_a_school_is_kept(self):
        profile = Profile(school="서울고등학교", school_rank=7)
        profile.update()
        self.assertEqual(Profile.load(profile.dump()), profile)
        self.assertEqual((Profile().school, Profile().school_rank), ("", 0))

    def test_what_a_product_brings(self):
        now, profile = time.time(), Profile()
        profile.update()
        self.have(profile, "PF0HT10005D007", "PF0HT10005D007", "PP0HT10006D030",    # a pack
                  "PF0HT10020C001", "PF0HT10020C001", "PD0TT20062D000")
        self.assertAlmostEqual(profile.items["T10005"].end, now + 44 * 86400, delta=1)
        self.assertEqual((profile.items["T10020"].count, profile.items["T20062"].end),
                         (2, FOR_EVER))
        self.assertEqual(profile.points, START_POINTS + 2000)
        with self.assertRaises(Refused):
            self.have(profile, "PD0TT20062D000")                    # it has that for ever
        self.assertEqual(Profile.load(profile.dump()), profile)
        self.assertFalse(profile.outdated)
        with mock.patch.object(time, "time", lambda: now + 45 * 86400):
            self.assertTrue(profile.outdated)
            self.assertEqual(sorted(Profile.load(profile.dump()).items), ["T10020", "T20062"])

    def test_a_new_day(self):
        profile = Profile()
        profile.update()
        profile.count_room()
        profile.earn(30)
        self.assertFalse(profile.outdated)
        with mock.patch.object(time, "time", lambda now=time.time(): now + 86400):
            self.assertTrue(profile.outdated)
            profile.update()
        self.assertEqual((profile.rooms, profile.earned), (0, 0))

    def test_a_club(self):
        now, day = time.time(), 86400
        free, royal = PRODUCTS["PM0HT10002D030"], PRODUCTS["PM0HT10001D030"]    # 5500 and 9900
        profile = Profile(points=15_000)
        self.have(profile, "PU0HT10003D030", "PF0HT10005D007")
        with mock.patch.object(time, "time") as clock:
            clock.return_value = now + 15 * day                     # half of the first is left
            profile.update()
            refund = profile.refunds(free)["PU0HT10003D030"]
            self.assertAlmostEqual(refund, 3500, delta=1)
            profile.buy(free, 1)
            self.assertEqual((profile.points, profile.items, profile.effects, profile.room_host),
                             (15_000 - 5500 + refund + 1000, {}, {"T10003"}, True))
            clock.return_value += 21 * day                          # 9 days are
            self.assertEqual(profile.refunds(royal), {"PM0HT10002D030": 1650})
            profile.buy(royal, 1)
            self.assertEqual(sorted(profile.effects), ["T10003", "T10004", "T10005"])
            self.assertEqual(profile.payments[0].end, profile.payments[1].start)
            points = profile.points                                 # 5749 or 5750
            clock.return_value += 31 * day                          # too few for a second month
            profile.update()
            self.assertEqual((profile.club, profile.effects, profile.points), ("", set(), points))
            profile.points = 30_000
            profile.update()
            self.assertEqual(profile.club, "")                      # it does not come back
            profile.buy(royal, 1)
            clock.return_value += 61 * day
            profile.update()                                        # has been away for two
            self.assertEqual((len(profile.payments), profile.points), (5, 30_000 - 3 * 8400))
            self.assertEqual(Profile.load(profile.dump()), profile)
            profile.leaving = True
            clock.return_value += 30 * day
            profile.update()
            self.assertEqual((len(profile.payments), profile.club, profile.leaving), (5, "", False))

    def test_items_that_act_at_once(self):
        profile = self.have(Profile(), "PF0HT10017C001", "PF0HT10018C001")
        self.assertEqual((profile.record.rating, profile.record.best_grade, profile.items,
                          profile.points), (3000, 1, {}, START_POINTS + GRADE_REWARD))
        self.have(profile, "PF0HT10019C001")
        self.assertEqual((profile.record.rating, profile.record.best_grade), (0, 1))
        profile.record = Record(rating=500, best_grade=3, wins=5)
        self.have(profile, "PF0HT10016C001")
        self.assertEqual(profile.record, Record(rating=500, best_grade=3))

    def test_products_for_some_players(self):
        for code, no, yes in (
                ("PF0HT10018C001", dict(rating=73_000), dict(rating=72_999)),
                ("PF0HT10021H003", dict(rating=52_200), dict(rating=52_199)),
                ("PD0TT30056D030", dict(rating=79_999), dict(rating=80_000)),
                ("PD0TT20054D030", dict(losses=99), dict(losses=100)),
                ("PD0TT20016U000", dict(max_combo=12), dict(max_combo=13)),
                ("PD0TT30008U000", dict(wins=999), dict(wins=1000))):
            with self.subTest(code):
                with self.assertRaises(Refused):
                    self.have(Profile(record=Record(**no)), code)
                self.have(Profile(record=Record(**yes)), code)

    def test_slots(self):
        profile = Profile()
        for slots in [8, 12, 16] + [40] * 8:
            self.have(profile, "PI0TT90002U000") if slots < 40 else self.have(
                profile, *["PI0TT90002U000"] * 6)
            self.assertEqual(profile.slots(EMBLEM), slots)
        self.assertEqual(profile.slots(TITLE), 4)

    def test_paying(self):
        profile, product = Profile(points=1000), PRODUCTS["PF0HT10005D003"]     # 150
        profile.pay(product, 6)
        self.assertEqual(profile.points, 100)
        with self.assertRaises(Refused):
            profile.pay(product, 1)
        with self.assertRaises(Refused):                # these are only found in cubes
            Profile(points=10 ** 9).pay(CUBE[0], 1)

    def test_a_record(self):
        record = Record()
        for won in (True, True, False, True):
            record.count(won, combo=3)
        self.assertEqual((record.wins, record.losses, record.streak, record.best_streak,
                          record.max_combo), (3, 1, 1, 2, 3))
        for speed in (40, 60):
            record.measure(speed, speed / 4)
        self.assertEqual((record.speed, record.attack_speed), (50, 12.5))
        record = Record(speed=50, attack_speed=11, measured=200)
        record.measure(151, 22)
        self.assertEqual((record.speed, record.attack_speed), (51, 12))

    def test_missions(self):
        done = Record(max_combo=10, wins=1000)
        self.assertEqual([mission.done(done) for mission in MISSIONS.values()],
                         [True, False, True, False])


class RankTest(unittest.TestCase):
    def test_ranks_match_a_full_sort(self):
        database = Database()
        self.addCleanup(database.db.close)
        results = {0: [500, 300, 300, 100, 0], 1: [4000, 3000, 3000, 9000, 0]}
        for number in range(5):
            database.add_account(f"p{number}", b"", b"", "M")
            with database.changing(f"p{number}") as [profile]:
                for mode, values in results.items():
                    profile.solo_game(mode, values[number])
        profiles = [database.profile(f"p{number}") for number in range(5)]
        self.assertEqual([database.rank(0, each) for each in profiles],
                         [(1, 4), (2, 4), (2, 4), (4, 4), (0, 4)])
        self.assertEqual([database.rank(1, each) for each in profiles],
                         [(3, 4), (1, 4), (1, 4), (4, 4), (0, 4)])

    def test_the_best_five(self):
        profile, bests = Profile(), defaultdict(list)
        for mode, result in ((0, 300), (0, 100), (0, 200), (0, 50), (0, 50), (0, 40),
                             (1, 9000), (1, 7000), (1, 0)):
            profile.solo_game(mode, result)
            bests[mode] = [value for value, _ in profile.solo[mode].top]
        self.assertEqual(bests, {0: [300, 200, 100, 50, 50], 1: [7000, 9000]})
        self.assertEqual([solo.plays for solo in profile.solo], [6, 3, 0])


class DatabaseTest(unittest.TestCase):
    def test_channels_keep_each_others_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            one, two = (Database(Path(folder) / "tet4.db") for _ in range(2))
            one.add_account("alice", b"", b"", "M")
            with one.changing("alice") as [profile]:
                profile.points += 30
            with two.changing("alice", "alice") as [profile, same]:     # a gift to herself
                self.assertIs(profile, same)
                profile.points -= 100
            with self.assertRaises(Refused), one.changing("alice") as [profile]:
                profile.points = 0
                raise Refused
            self.assertEqual(one.profile("alice").points, START_POINTS - 70)
            self.assertTrue(one.arrive("alice", 1))
            self.assertFalse(two.arrive("alice", 2))    # in one channel only
            one.depart("alice")
            self.assertTrue(two.arrive("alice", 2))
            self.assertEqual(one.counts(), {2: 1})
            one.db.close()
            two.db.close()


if __name__ == "__main__":
    unittest.main()
