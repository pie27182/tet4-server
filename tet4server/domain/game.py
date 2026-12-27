"""A multiplayer game: its players and their teams, who is out, and everyone's place.

The clients run the game. Each reports when its own player is out of it, with the
player's statistics. The places are those of the client's own judge (CTetJudge), so the
result board agrees with what the players saw during the game.
"""
import time
from dataclasses import dataclass, fields

from ..config import NO_ITEMS, PAINTING, RACE, SPEED_LINES

MOST = 4_000_000    # no statistic is above this: in thousandths it still fits in a u32


@dataclass(frozen=True)
class Play:
    """A player's statistics in a game, counted by its client. The result board shows the
    ones that belong to the mode."""
    out: int = 1                 # 0: still in when somebody finished the race
    lines: int = 0               # lines cleared
    speed: float = 0.0           # the same a minute (평속)
    attack_lines: int = 0        # lines sent to the others; in a race, the blocks to clear
    attack_speed: float = 0.0    # the same a minute (공속)
    max_combo: int = 0
    cleared: int = 0             # survival: lines cleared; race: blocks cleared
    time: int = 0                # survival, race and painting: milliseconds until out
    percent: float = 0.0         # painting: the part of the map done, up to 1
    skips: int = 0               # painting: pieces skipped

    @classmethod
    def reported(cls, report: dict) -> "Play":
        """The statistics in a client's report, within bounds (a NaN becomes 0)."""
        return cls(**{f.name: min(max(0, report[f.name]), MOST) for f in fields(cls)})


class Game:
    def __init__(self, mode: bytes, teams: dict[bytes, int]):
        self.mode = mode         # the room's mode letter
        self.teams = teams       # the players, each with its team: 1 to 3, or 0 for none
        self.records: dict = {}  # their records (rating.Record) as the game started
        self.cubes: set[bytes] = set()  # who has won a Happy Cube in it
        self.unseen: set[bytes] = set()  # whose boards the members outside it do not see yet
        # The players out of it, first out first: their statistics, or None for a player
        # who left the room while still in the game.
        self.out: dict[bytes, Play | None] = {}
        self.started = time.monotonic()
        self.seconds = 0.0       # how long it lasted, until the last player was out

    def player_out(self, member_id: bytes, play: Play | None) -> bool:
        """Count a player out, once. True when that ended the game: everyone is out, the
        winners reported last."""
        if member_id not in self.teams or member_id in self.out:
            return False
        self.out[member_id] = play
        self.seconds = time.monotonic() - self.started
        return len(self.out) == len(self.teams)

    def places(self) -> list[tuple[int, bytes]]:
        """Everyone's place, the winners first. The last player in wins, and the others
        follow in the reverse order of going out. A race and a painting also end for all
        when somebody finishes: ahead of who went out before are then those still in, the
        most blocks cleared first, or the most painted, then the least time and skips.
        A team's members share the place of its best one (a race adds up their blocks),
        equal results share a place, and the next place follows without a gap."""
        results = {player: self._result(turn, play)
                   for turn, (player, play) in enumerate(self.out.items())}
        final = dict(results)
        for team in set(self.teams.values()) - {0}:
            members = [player for player in self.teams if self.teams[player] == team]
            best = max(results[player] for player in members)
            if self.mode == RACE and best[0]:
                best = 1, sum(blocks for still_in, blocks in map(results.get, members)
                              if still_in)
            final.update(dict.fromkeys(members, best))
        ranks = sorted(set(final.values()), reverse=True)
        order = sorted(final, key=lambda player: (final[player], results[player]), reverse=True)
        return [(ranks.index(final[player]) + 1, player) for player in order]

    def _result(self, turn: int, play: Play | None) -> tuple[int, ...]:
        """What the places compare, larger being better, for the player out in this turn."""
        if play and self.mode == RACE and not play.out:
            return 1, play.cleared
        if play and self.mode == PAINTING:
            return 1, int(play.percent * 100), -(play.time // 1000), -play.skips
        return 0, turn

    def measures(self, play: Play | None) -> bool:
        """Whether a player's average speeds take this game in: the client takes the games
        without items in which the player cleared a few lines."""
        return self.mode == NO_ITEMS and play is not None and play.lines >= SPEED_LINES
