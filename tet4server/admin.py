"""Local operator commands for a running server's player database."""
import argparse
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from .database import Database
from .rules.goods import ADDED_RATING, NO_RATING, PRODUCTS, RECORD_ERASER
from .rules.profile import Refused

MAX_BALANCE = (1 << 53) - 1    # exact in browsers as well as in the wire's u64
MAX_COUNT = (1 << 32) - 1     # the inventory's item count
RECORD_ITEMS = {*ADDED_RATING, NO_RATING, RECORD_ERASER}
CATALOG = {code: product for code, product in PRODUCTS.items()
           if not product.club and RECORD_ITEMS.isdisjoint(product.items)}


def positive(text: str) -> int:
    value = int(text)
    if not 0 < value <= MAX_BALANCE:
        raise argparse.ArgumentTypeError(f"expected a whole number from 1 to {MAX_BALANCE}")
    return value


def whole(text: str) -> int:
    value = int(text)
    if not 0 <= value <= MAX_COUNT:
        raise argparse.ArgumentTypeError(f"expected a whole number from 0 to {MAX_COUNT}")
    return value


def run(database: Database, args: argparse.Namespace) -> None:
    account = database.account_of(args.nickname)
    if account is None:
        raise ValueError(f"No player with nickname {args.nickname!r}.")
    if args.command == "show":
        profile = database.profile(account)
        print(json.dumps(dict(nickname=args.nickname, tp=profile.points, cubes=profile.cubes,
                              items={code: asdict(item) for code, item in profile.items.items()}),
                         ensure_ascii=False, indent=2))
        return

    with database.changing(account) as [profile]:
        if database.nickname(account) != args.nickname:
            raise ValueError(f"Player {args.nickname!r} changed nickname. Try again.")
        if args.command == "grant-item":
            product = CATALOG.get(args.code)
            if product is None:
                raise ValueError(f"Product {args.code!r} is unavailable for grants. See catalog.")
            profile.add(product)
            if any(profile.items[code].count > MAX_COUNT for code in product.items):
                raise ValueError("The grant would exceed the inventory count limit.")
            detail = product.code
        elif args.command == "grant-tp":
            profile.points += args.amount
            detail = str(args.amount)
        elif args.command == "set-school":
            name = re.sub(r"[^\w ]", "", args.name).encode("cp949", "ignore")
            profile.school = name.decode("cp949", "ignore").strip()
            profile.school_rank = args.rank
            detail = f"{profile.school}:{profile.school_rank}"
        else:
            profile.cubes += args.amount
            detail = str(args.amount)
        if profile.points > MAX_BALANCE or profile.cubes > MAX_BALANCE:
            raise ValueError(f"The grant would exceed the balance limit of {MAX_BALANCE}.")
        database.log_grant(account, args.command, detail)
    if args.command == "set-school":
        print(f"Set {args.nickname}'s school to {profile.school!r}, rank {profile.school_rank}.")
    else:
        print(f"Granted {detail} to {args.nickname}. TP {profile.points}, Happy Cubes {profile.cubes}.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="the server's existing SQLite database")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("catalog", help="list product codes available for grants")
    commands.add_parser("show", help="show a player's balances and items").add_argument("nickname")
    for command, help_text, argument, convert in (
        ("grant-item", "grant one shop product", "code", str.upper),
        ("grant-tp", "add TP", "amount", positive),
        ("grant-cubes", "add Happy Cubes", "amount", positive),
    ):
        grant = commands.add_parser(command, help=help_text)
        grant.add_argument("nickname")
        grant.add_argument(argument, type=convert)
    school = commands.add_parser("set-school", help="set a player's school and rank in it")
    school.add_argument("nickname")
    school.add_argument("name")
    school.add_argument("rank", nargs="?", type=whole, default=0)
    args = parser.parse_args(argv)
    if args.command == "catalog":
        for code, product in CATALOG.items():
            print(f"{code}\t{product.tab}\t{product.name}")
        return
    if args.db is None:
        parser.error("--db is required for this command")
    try:
        database = Database(args.db, existing=True)
        with closing(database.db):
            run(database, args)
    except Refused:
        parser.exit(1, "Grant refused by the shop's inventory or eligibility rules.\n")
    except (ValueError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
