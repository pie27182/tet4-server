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
    profile TEXT NOT NULL DEFAULT '{}',                 -- rules/profile.py, as JSON
    marathon INTEGER, forty_lines INTEGER, ultra INTEGER);  -- its best results, for the ranks
CREATE INDEX IF NOT EXISTS marathon ON players (marathon);
CREATE INDEX IF NOT EXISTS forty_lines ON players (forty_lines);
CREATE INDEX IF NOT EXISTS ultra ON players (ultra);
CREATE TABLE IF NOT EXISTS places (                     -- of the players who are online
    account TEXT PRIMARY KEY, channel INTEGER NOT NULL,
    room INTEGER, options TEXT);                        -- NULL: in the lobby; room 0: Single Mode
CREATE TABLE IF NOT EXISTS games (                      -- with players who sit them out
    channel INTEGER NOT NULL, room INTEGER NOT NULL,
    game TEXT NOT NULL,                                 -- client/views.py, as JSON
    PRIMARY KEY (channel, room)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS friends (                    -- who has asked whom, or agreed: friends
    friend TEXT NOT NULL, account TEXT NOT NULL,        -- stand here both ways
    PRIMARY KEY (friend, account)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS asked ON friends (account);
CREATE TABLE IF NOT EXISTS reports (                    -- of players by players (신고)
    time REAL NOT NULL, channel INTEGER NOT NULL, reporter TEXT NOT NULL,
    reported TEXT NOT NULL, reason TEXT NOT NULL,
    chat TEXT NOT NULL);                                -- JSON: [time, player, text], ...
CREATE TABLE IF NOT EXISTS notices (                    -- of the operators, each shown once to
    id INTEGER PRIMARY KEY AUTOINCREMENT,               -- everyone online
    text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS admin_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    time REAL NOT NULL, account TEXT NOT NULL,
    action TEXT NOT NULL, detail TEXT NOT NULL);
"""


def hash_password(password: str, salt: bytes) -> bytes:
    """Slow on purpose: call it in a thread."""
    return hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)


class Database:
    def __init__(self, path: Path | None = None, *, existing: bool = False):
        """Without a path everything is forgotten in the end."""
        if existing and path is None:
            raise ValueError("An existing database path is required.")
        address = path.resolve().as_uri() + "?mode=rw" if existing else path or ":memory:"
        self.db = sqlite3.connect(address, uri=existing, timeout=10, isolation_level=None)
        try:
            if existing:
                self.db.execute("SELECT account, nickname, profile FROM players LIMIT 0")
            self.db.execute("PRAGMA journal_mode = WAL")
            self.db.execute("PRAGMA synchronous = NORMAL")
            self.db.executescript(SCHEMA)
        except sqlite3.Error:
            self.db.close()
            raise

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

    def new_ticket(self, account: str, *, shared_piece_bag: bool = False) -> str:
        ticket = secrets.token_hex(16)
        self.db.execute("UPDATE players SET ticket = ?, expires = ? WHERE account = ?",
                        ((":" if shared_piece_bag else "") + ticket,
                         time.time() + TICKET_HOURS * 3600, account))
        return ticket

    def log_in(self, account: str, ticket: str) -> tuple[str | None, str | None]:
        """The gender, None if the ticket is not good, and the nickname, None before it is
        chosen."""
        gender, nickname, _ = self.ticket_session(account, ticket)
        return gender, nickname

    def ticket_session(self, account: str, ticket: str) -> tuple[str | None, str | None, bool]:
        """Read identity and any launcher capability from the same unexpired ticket."""
        if ticket.startswith(":"):
            return None, None, False
        marked = ":" + ticket
        gender, nickname, shared = self._one(
            "SELECT gender, nickname, ticket = ? FROM players "
            "WHERE account = ? AND ticket IN (?, ?) AND expires > ?",
            marked, account, ticket, marked, time.time())
        return gender, nickname, bool(shared)

    def account_of(self, nickname: str) -> str | None:
        return self._one("SELECT account FROM players WHERE nickname = ?", nickname)[0]

    def nickname(self, account: str) -> str | None:
        return self._one("SELECT nickname FROM players WHERE account = ?", account)[0]

    def gender(self, account: str) -> str | None:
        return self._one("SELECT gender FROM players WHERE account = ?", account)[0]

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

    def arrive(self, account: str, channel: int) -> bool:
        """False if the player is in some channel already."""
        return self._changed("INSERT INTO places (account, channel) VALUES (?, ?)",
                             account, channel)

    def move(self, account: str, room: int | None = None, options: str | None = None) -> None:
        """Into a room, or back to the lobby."""
        self.db.execute("UPDATE places SET room = ?, options = ? WHERE account = ?",
                        (room, options, account))

    def room(self, account: str) -> int | None:
        """None: in the lobby, or offline."""
        return self._one("SELECT room FROM places WHERE account = ?", account)[0]

    def depart(self, account: str) -> None:
        self.db.execute("DELETE FROM places WHERE account = ?", (account,))

    def clear(self, channel: int) -> None:
        """Nobody is there: the channel starts or stops."""
        self.db.execute("DELETE FROM places WHERE channel = ?", (channel,))
        self.db.execute("DELETE FROM games WHERE channel = ?", (channel,))

    def counts(self) -> dict[int, int]:
        """The players in each channel that has any."""
        return dict(self.db.execute("SELECT channel, count(*) FROM places GROUP BY channel"))

    # ---- games that somebody watches

    def show_game(self, channel: int, room: int, game: dict | None) -> None:
        """What those who sit it out see of it; None: nobody does, or it is over."""
        if game:
            self.db.execute("INSERT OR REPLACE INTO games VALUES (?, ?, ?)",
                            (channel, room, json.dumps(game)))
        else:
            self.db.execute("DELETE FROM games WHERE channel = ? AND room = ?", (channel, room))

    def game(self, account: str) -> dict | None:
        """The one in the player's room."""
        text, = self._one("SELECT game FROM places JOIN games USING (channel, room) "
                          "WHERE account = ?", account)
        return text and json.loads(text)

    # ---- friends

    def befriend(self, account: str, friend: str) -> bool:
        """Ask another player, or agree to being asked; whether they are friends now."""
        self.db.execute("INSERT OR IGNORE INTO friends VALUES (?, ?)", (friend, account))
        return self._one("SELECT count(*) FROM friends WHERE friend = ? AND account = ?",
                         account, friend)[0] > 0

    def part(self, account: str, friend: str) -> None:
        """No friends any more, or never."""
        self.db.execute("DELETE FROM friends WHERE (friend, account) IN (VALUES (?, ?), (?, ?))",
                        (account, friend, friend, account))

    def asked(self, account: str) -> int:
        """How many a player has asked, or agreed to."""
        return self._one("SELECT count(*) FROM friends WHERE account = ?", account)[0]

    def friends(self, account: str) -> list[dict]:
        """Who has asked this player, or agreed to, and where they are."""
        found = self.db.execute("""
            SELECT iif(EXISTS (SELECT * FROM friends AS mine WHERE mine.account = friends.friend
                               AND mine.friend = friends.account), 'friend', 'request') AS event,
                   players.rowid AS id, nickname AS name, gender,
                   coalesce(json_extract(profile, '$.record.rating'), 0) AS rating,
                   channel, room, options
            FROM friends JOIN players USING (account) LEFT JOIN places USING (account)
            WHERE friends.friend = ?""", (account,))
        names = [name for name, *_ in found.description]
        return [dict(zip(names, row)) for row in found]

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

    # ---- notices

    def notices(self, last: int) -> dict[int, str]:
        """Those after the last one."""
        return dict(self.db.execute("SELECT id, text FROM notices WHERE id > ?", (last,)))

    # ---- operator grants

    def log_grant(self, account: str, action: str, detail: str) -> None:
        """Record a grant in the same transaction as the profile change."""
        self.db.execute("INSERT INTO admin_changes (time, account, action, detail) "
                        "VALUES (?, ?, ?, ?)", (time.time(), account, action, detail))

    def last_grant(self) -> int:
        return self._one("SELECT coalesce(max(id), 0) FROM admin_changes")[0]

    def grants_since(self, last: int) -> list[tuple[int, str, str]]:
        return self.db.execute("SELECT id, account, action FROM admin_changes "
                               "WHERE id > ? ORDER BY id", (last,)).fetchall()
