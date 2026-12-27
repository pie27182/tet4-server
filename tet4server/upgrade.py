"""Takes over the database of a server up to version 0.1.6, once."""
import json
import sqlite3
from contextlib import closing
from dataclasses import fields
from pathlib import Path

from .database import Database
from .rules.profile import FOR_EVER, Gift, Item, Profile, Record, Solo


def upgrade(path: Path) -> None:
    """Write a new file in place of the old one, which is kept beside it as FILE.old."""
    if not path.exists():
        return
    with closing(sqlite3.connect(path)) as old:
        names = [name for name, in old.execute("SELECT name FROM sqlite_master")]
        if "wallets" not in names:
            return
        old.execute("PRAGMA journal_mode = DELETE")     # everything into the one file
        old.row_factory = sqlite3.Row
        tables = {name: [dict(row) for row in old.execute(f"SELECT * FROM {name}")]
                  for name in names if not name.startswith("sqlite_")}
    fresh = path.with_name(path.name + ".new")
    fresh.unlink(missing_ok=True)
    copy(tables, Database(fresh))
    path.replace(path.with_name(path.name + ".old"))
    fresh.replace(path)


def copy(tables: dict[str, list[dict]], database: Database) -> None:
    """The first versions lack some tables and columns."""
    nicknames = {row["account"]: row["nickname"] for row in tables.get("nicknames", [])}
    owners = {}                                 # by nickname, as the other tables have it
    for row in tables["accounts"]:
        account = row["name"]
        nickname = nicknames.get(account, account)
        owners[nickname] = account
        database.add_account(account, row["salt"], row["hash"], "M")
        database.rename(account, text(nickname))
    for wallet in tables["wallets"]:
        if wallet["name"] in owners:
            with database.changing(owners[wallet["name"]]) as [profile]:
                keep_wallet(profile, {"record": "{}", "cubes": 0, "gifts": "[]", **wallet})
    for games in tables["single_mode"]:
        if games["name"] in owners:
            with database.changing(owners[games["name"]]) as [profile]:
                profile.solo[games["mode"]] = Solo(games["plays"], json.loads(games["top"]))
    database.db.executemany("INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?)",
                            [tuple(row.values()) for row in tables.get("reports", [])])
    database.db.close()


def keep_wallet(profile: Profile, wallet: dict) -> None:
    record = json.loads(wallet["record"])
    profile.points, profile.cubes = wallet["points"], wallet["cubes"]
    profile.emblem, profile.title = wallet["emblem"], wallet["title"]
    profile.record = Record(**{field.name: record[field.name] for field in fields(Record)
                               if field.name in record})
    profile.day = record.get("day", "")
    profile.rooms, profile.earned = record.get("today_rooms", 0), record.get("today_tp", 0)
    for item in json.loads(wallet["items"]):
        kept = Item(item["start"], item["end"], item["count"])
        if kept.end >= FOR_EVER:
            kept.count += 1                     # it counted the ones after the first
        profile.items[item["code"]] = kept
    profile.gifts = [Gift(gift["id"], gift["code"], text(gift["sender"]), text(gift["message"]),
                          gift["received"]) for gift in json.loads(wallet["gifts"])]


def text(stored: str) -> str:
    """Names were kept byte for byte as the client sends them."""
    return stored.encode("latin-1").decode("cp949", "surrogateescape")
