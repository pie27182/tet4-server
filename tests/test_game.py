"""Places at the end of a multiplayer game, as the client's own judge gives them: by who
went out last, by the blocks cleared in a race, by the painting; teams, equal results and
players who left; and the statistics a client reports."""
import math
import unittest

from tet4server.domain.game import MOST, Game, Play


def places(mode: bytes, out: list[tuple[str, Play | None]],
           teams: dict[str, int] | None = None) -> list[tuple[int, str]]:
    """The places of a game in which these players went out in this order."""
    game = Game(mode, teams or {player: 0 for player, _ in out})
    ended = [game.player_out(player, play) for player, play in out]
    assert ended == [False] * (len(out) - 1) + [True]
    return game.places()


class PlacesTest(unittest.TestCase):
    def test_the_last_one_in_wins(self):
        out = [("ann", Play()), ("ben", None), ("cid", Play()), ("dan", Play())]
        for mode in (b"Y", b"N", b"S"):
            self.assertEqual(places(mode, out), [(1, "dan"), (2, "cid"), (3, "ben"), (4, "ann")])

    def test_a_team_shares_the_place_of_its_best(self):
        teams = {"ann": 1, "ben": 2, "cid": 3, "dan": 1, "eva": 2, "fay": 3}
        out = [(player, Play()) for player in ("dan", "ben", "eva", "cid", "fay", "ann")]
        self.assertEqual(places(b"N", out, teams),
                         [(1, "ann"), (1, "dan"), (2, "fay"), (2, "cid"), (3, "eva"), (3, "ben")])

    def test_a_finished_race_goes_by_blocks(self):
        def still_in(cleared: int) -> Play:
            return Play(out=0, cleared=cleared)

        # eva topped out before ben finished, and cid left before that
        early = [("cid", None), ("eva", Play(cleared=25))]
        out = early + [("ann", still_in(12)), ("ben", still_in(30)), ("dan", still_in(12))]
        self.assertEqual(places(b"R", out),
                         [(1, "ben"), (2, "ann"), (2, "dan"), (3, "eva"), (4, "cid")])
        # A team counts by the sum of those still in.
        teams = {"ann": 1, "ben": 2, "cid": 2, "dan": 1, "eva": 1}
        self.assertEqual(places(b"R", out, teams),
                         [(1, "ben"), (1, "cid"), (2, "ann"), (2, "dan"), (2, "eva")])

    def test_a_race_nobody_finished(self):
        out = [("ann", Play(cleared=33)), ("ben", Play(cleared=25)), ("cid", Play(cleared=20))]
        self.assertEqual(places(b"R", out), [(1, "cid"), (2, "ben"), (3, "ann")])

    def test_a_painting_goes_by_percent_then_time_then_skips(self):
        done = dict(percent=1.0, time=61_200)
        out = [("ann", Play(percent=0.505, time=90_000)), ("ben", Play(**done, skips=2)),
               ("cid", Play(percent=0.509, time=90_900)), ("dan", Play(**done, skips=1)),
               ("eva", Play(percent=0.5, time=80_000)), ("fay", None)]
        self.assertEqual(places(b"H", out), [(1, "dan"), (2, "ben"), (3, "eva"),
                                             (4, "ann"), (4, "cid"), (5, "fay")])

    def test_only_a_player_in_the_game_goes_out(self):
        game = Game(b"N", {"ann": 0, "ben": 0})
        self.assertFalse(game.player_out("watcher", Play()))
        self.assertFalse(game.player_out("ann", Play()))
        self.assertFalse(game.player_out("ann", Play()))
        self.assertTrue(game.player_out("ben", Play()))


class PlayTest(unittest.TestCase):
    def test_reported_numbers_are_bounded(self):
        report = dict.fromkeys(vars(Play()), 5)
        report.update(speed=math.nan, attack_speed=math.inf, percent=-1.0, lines=0xFFFFFFFF)
        play = Play.reported(report)
        self.assertEqual((play.speed, play.attack_speed, play.percent, play.lines, play.skips),
                         (0.0, MOST, 0.0, MOST, 5))

    def test_which_games_measure_speed(self):
        enough, few = Play(lines=5), Play(lines=4)
        self.assertEqual([Game(b"N", {}).measures(play) for play in (enough, few, None)],
                         [True, False, False])
        self.assertFalse(Game(b"Y", {}).measures(enough))


if __name__ == "__main__":
    unittest.main()
