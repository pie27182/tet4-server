"""A multiplayer game: who is out, everyone's place, and what the game brings them.

The clients play it among themselves; each says when its player is out, with the player's
figures. The places are those of the client's own judge, so that the result board agrees with
what the players saw.
"""
import math
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from enum import Enum, auto

from ..settings import (GAME_TP, GOLD_COIN_TP, HOST_TP, PLUS_HOST_BONUS, SHORTEST_GAME,
                        SUPER_HOST_BONUS)
from .goods import GOLD_COIN, PLUS_HOST, RATING_TIME, SUPER_HOST
from .profile import Record
from .rating import change


class Mode(Enum):
    ITEMS = auto()
    NO_ITEMS = auto()
    RACE = auto()               # to a number of blocks cleared
    SURVIVAL = auto()
    PAINTING = auto()           # a picture to fill


@dataclass
class Figures:
    """A player's game as its client counted it."""
    still_in: bool = False      # when somebody finished the race
    lines: int = 0
    speed: float = 0            # lines a minute
    attack_lines: int = 0       # lines sent; in a race the blocks to clear
    attack_speed: float = 0     # the same a minute
    max_combo: int = 0
    cleared: int = 0            # survival: lines; race: blocks
    time: int = 0               # ms until out
    percent: float = 0          # of the painting, up to 1
    skips: int = 0              # pieces skipped in it


@dataclass
class Result:
    """What a game brought a player."""
    place: int
    figures: Figures | None     # None: the player left it
    before: Record
    after: Record
    bonus: int                  # the part of the 내공 that the host's item added
    points: int                 # TP
    reward: int                 # and those for a new grade
    items: set[str]
    emblem: str


class Match:
    def __init__(self, mode: Mode, teams: dict, host):
        self.mode = mode
        self.teams = teams                  # the players, each with its team; 0: for itself
        self.host = host
        self.ratings = {player: player.profile.record.rating for player in teams}
        self.out: dict = {}                 # who is out, in this order: Figures, None if gone
        self.results: dict = {}             # by player, once booked
        self.cubes: set = set()             # who won a Happy Cube
        self.started = time.monotonic()
        self.seconds = 0.0                  # until somebody was out last

    def drop(self, player, figures: Figures | None) -> bool:
        """The player is out; False if it was before, or never in."""
        if player not in self.teams or player in self.out:
            return False
        self.out[player] = figures
        self.seconds = time.monotonic() - self.started
        return True

    @property
    def over(self) -> bool:
        return len(self.out) == len(self.teams)

    @property
    def void(self) -> bool:
        """It ended before it really began, or the client's own rule for teams: together they
        must clear more lines than there are players, or a block of the race."""
        known = [figures for figures in self.out.values() if figures]
        return self.seconds < SHORTEST_GAME or (
            0 not in self.teams.values()
            and sum(figures.lines for figures in known) <= len(self.teams)
            and not (self.mode is Mode.RACE and any(figures.cleared for figures in known)))

    def places(self) -> dict:
        """Everyone's place, the winner first. Those still playing are ahead of those out,
        and of these the last one out is first; but a race and a painting go by what a player
        got done when somebody finished it. A team has the place of its best player (in a race
        it adds up), equal results share a place, and the next one follows without a gap."""
        own = {player: self._score(player, turn) for turn, player in enumerate(
            [*self.out, *(player for player in self.teams if player not in self.out)])}
        score = dict(own)
        for team in set(self.teams.values()) - {0}:
            scores = [own[player] for player in self.teams if self.teams[player] == team]
            best = max(scores)
            if self.mode is Mode.RACE and best[0] == 1:
                best = 1, sum(blocks for finished, blocks in scores if finished)
            score.update({player: best for player in self.teams if self.teams[player] == team})
        ranking = sorted(set(score.values()), reverse=True)
        return {player: ranking.index(score[player]) + 1 for player in
                sorted(score, key=lambda player: (score[player], own[player]), reverse=True)}

    def _score(self, player, turn: int) -> tuple:
        figures = self.out.get(player)
        if player not in self.out:
            return 2, turn
        if figures and self.mode is Mode.RACE and figures.still_in:
            return 1, figures.cleared
        if figures and self.mode is Mode.PAINTING:
            return 1, int(figures.percent * 100), -(figures.time // 1000), -figures.skips
        return 0, turn

    def book(self, lobby) -> list:
        """Keep what the game brings to those whose place is certain: to everyone when it is
        over, and before that, where the last one in wins, to a side that is out. Returns the
        players."""
        playing = {self.teams[player] or player for player in self.teams if player not in self.out}
        if playing and (self.void or self.mode in (Mode.RACE, Mode.PAINTING)):
            return []
        places = self.places()
        players = [player for player in places if player not in self.results
                   and (self.teams[player] or player) not in playing]
        for player in players:
            self.results[player] = self._book(lobby, player, places)
        return players

    def _book(self, lobby, player, places: dict) -> Result:
        place, figures, own = places[player], self.out[player], player.profile
        if self.void:
            return Result(place, figures, own.record, own.record, 0, 0, 0, set(own.items),
                          own.emblem)
        sides = defaultdict(list)
        for other, its in places.items():
            sides[its].append(self.ratings[other])
        gain = change(self.ratings[player], place, sides, left=figures is None)
        with lobby.changing(player.account) as [profile]:
            before, items, bonus, points = replace(profile.record), set(profile.items), 0, 0
            if figures:
                percent = (0 if player is not self.host else SUPER_HOST_BONUS if SUPER_HOST in items
                           else PLUS_HOST_BONUS if PLUS_HOST in items else 0)
                bonus = max(gain, 0) * percent // 100
                if gain > 0 and items & RATING_TIME:
                    gain *= 2
                points = GAME_TP * (1 + sum(its > place for its in places.values()))
                points += HOST_TP if percent else 0
                if profile.emblem == GOLD_COIN:
                    points = math.ceil(points * (100 + GOLD_COIN_TP) / 100)
                points = profile.earn(points)
                profile.record.count(place == 1, figures.max_combo)
                if self.mode is Mode.NO_ITEMS and figures.lines >= 5:   # as the client measures
                    profile.record.measure(figures.speed, figures.attack_speed)
            else:
                profile.record.count(False)
            reward = profile.add_rating(gain + bonus)
            return Result(place, figures, before, replace(profile.record), bonus, points, reward,
                          items, profile.emblem)
