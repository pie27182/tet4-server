"""One SQLite file with a row for every player, which all channels share."""
import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .rules.profile import FORTY_LINES, Profile
from .settings import SCRYPT, TICKET_HOURS

BESTS = "marathon", "forty_lines", "ultra"
SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    account TEXT PRIMARY KEY,
    salt BLOB NOT NULL, hash BLOB NOT NULL,             -- of the password
    ticket TEXT, expires REAL,                          -- of the last login
    gender TEXT NOT NULL,                               -- M or F
    nickname TEXT UNIQUE,                               -- NULL until the player chose one
    channel INTEGER,                                    -- where the player is, NULL: offline
    profile TEXT NOT NULL DEFAULT '{}',                 -- rules/profile.py, as JSON
    marathon INTEGER, forty_lines INTEGER, ultra INTEGER);  -- its best results, for the ranks
CREATE INDEX IF NOT EXISTS online ON players (channel) WHERE channel IS NOT NULL;
CREATE INDEX IF NOT EXISTS marathon ON players (marathon);
CREATE INDEX IF NOT EXISTS forty_lines ON players (forty_lines);
CREATE INDEX IF NOT EXISTS ultra ON players (ultra);
CREATE TABLE IF NOT EXISTS reports (                    -- of players by players (신고)
    time REAL NOT NULL, channel INTEGER NOT NULL, reporter TEXT NOT NULL,
    reported TEXT NOT NULL, reason TEXT NOT NULL,
    chat TEXT NOT NULL);                                -- JSON: [time, player, text], ...
"""


def hash_password(password: str, salt: bytes) -> bytes:
    """Slow on purpose: call it in a thread."""
    return hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)


class Database:
    def __init__(self, path: Path | None = None):
        """Without a path everything is forgotten in the end."""
        self.db = sqlite3.connect(path or ":memory:", timeout=10, isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA synchronous = NORMAL")
        self.db.executescript(SCHEMA)

    def _one(self, sql: str, *values):
        """The first row, with None for every column if there is none."""
        found = self.db.execute(sql, values)
        return found.fetchone() or (None,) * len(found.description)

    # ---- accounts

    def add_account(self, account: str, salt: bytes, hash: bytes, gender: str) -> bool:
        """False if the name is taken."""
        return self._changed("INSERT INTO players (account, salt, hash, gender) "
                             "VALUES (?, ?, ?, ?)", account, salt, hash, gender)

    def password(self, account: str) -> tuple[bytes | None, bytes | None]:
        return self._one("SELECT salt, hash FROM players WHERE account = ?", account)

    def new_ticket(self, account: str) -> str:
        ticket = secrets.token_hex(16)
        self.db.execute("UPDATE players SET ticket = ?, expires = ? WHERE account = ?",
                        (ticket, time.time() + TICKET_HOURS * 3600, account))
        return ticket

    def log_in(self, account: str, ticket: str) -> tuple[str | None, str | None]:
        """The gender, None if the ticket is not good, and the nickname, None before it is
        chosen."""
        return self._one("SELECT gender, nickname FROM players WHERE account = ? AND ticket = ? "
                         "AND expires > ?", account, ticket, time.time())

    def account_of(self, nickname: str) -> str | None:
        return self._one("SELECT account FROM players WHERE nickname = ?", nickname)[0]

    def rename(self, account: str, nickname: str) -> bool:
        """False if another player has the nickname."""
        return self._changed("UPDATE players SET nickname = ? WHERE account = ?", nickname, account)

    def _changed(self, sql: str, *values) -> bool:
        try:
            self.db.execute(sql, values)
            return True
        except sqlite3.IntegrityError:
            return False

    # ---- who is where

    def arrive(self, account: str, channel: int) -> None:
        self.db.execute("UPDATE players SET channel = ? WHERE account = ?", (channel, account))

    def depart(self, account: str, channel: int) -> None:
        """Unless the player is in another channel by now."""
        self.db.execute("UPDATE players SET channel = NULL WHERE account = ? AND channel = ?",
                        (account, channel))

    def present(self, channel: int) -> set[str]:
        return {account for account, in self.db.execute(
            "SELECT account FROM players WHERE channel = ?", (channel,))}

    def clear(self, channel: int) -> None:
        """Nobody is there: the channel starts or stops."""
        self.db.execute("UPDATE players SET channel = NULL WHERE channel = ?", (channel,))

    def counts(self) -> dict[int, int]:
        """The players in each channel that has any."""
        return dict(self.db.execute("SELECT channel, count(*) FROM players "
                                    "WHERE channel IS NOT NULL GROUP BY channel"))

    # ---- profiles

    def profile(self, account: str) -> Profile:
        text, = self._one("SELECT profile FROM players WHERE account = ?", account)
        return Profile.load(text or "{}")

    @contextmanager
    def changing(self, *accounts: str):
        """These players' profiles, which are saved in the end unless something fails."""
        self.db.execute("BEGIN IMMEDIATE")      # no other channel writes from here on
        with self.db:                           # commits, or rolls back
            profiles = {account: self.profile(account) for account in accounts}
            yield [profiles[account] for account in accounts]
            for account, profile in profiles.items():
                profile.update()
                bests = [solo.top[0][0] if solo.top else None for solo in profile.solo]
                self.db.execute(
                    f"UPDATE players SET profile = ?, {' = ?, '.join(BESTS)} = ? WHERE account = ?",
                    (profile.dump(), *bests, account))

    def rank(self, mode: int, profile: Profile) -> tuple[int, int]:
        """The place of a player's best in a Single Mode among everyone's, 0 for none, and how
        many have one."""
        column, top = BESTS[mode], profile.solo[mode].top
        ranked, = self._one(f"SELECT count({column}) FROM players")
        if not top:
            return 0, ranked
        better, = self._one(f"SELECT count(*) FROM players WHERE {column} "
                            f"{'<' if mode == FORTY_LINES else '>'} ?", top[0][0])
        return better + 1, ranked

    # ---- reports

    def report(self, channel: int, reporter: str, reported: str, reason: str,
               chat: list[list[str]]) -> None:
        self.db.execute("INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?)", (
            time.time(), channel, reporter, reported, reason, json.dumps(chat)))
