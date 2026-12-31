"""The account service, which the launcher uses: a line of JSON each way.

    {"op": "register", "name": "alice", "password": "...", "gender": "F"}
    {"op": "login", "name": "alice", "password": "..."}
    {"op": "friends", "name": "alice", "ticket": "..."}         the rest is in friends.py
    {"ok": true, "ticket": "..."}   or   {"ok": false, "error": "..."}

The launcher starts the client with the ticket, and the client shows it when it enters a channel.
Whoever listens on the network can read it there, as the client's cipher has no secret: so it
expires, and passwords go nowhere but here, through TLS on a public server.
"""
import asyncio
import hmac
import json
import logging
import re
import secrets
import time
from collections import defaultdict, deque

from .database import Database, hash_password
from .friends import Friends
from .settings import ACCOUNT_NAME, FAILED_LOGINS, PASSWORD_LENGTH

log = logging.getLogger("tet4")


class Accounts:
    def __init__(self, database: Database):
        self.database = database
        self.friends = Friends(database)
        self.failures: dict[str, deque] = defaultdict(deque)    # when, by address

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        address = writer.get_extra_info("peername")[0]
        failures = self.failures[address]
        while failures and failures[0] < time.monotonic() - 60:
            failures.popleft()
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 30))
            op = request.pop("op")
            capability = request.pop("launcher", None)
            if capability is not None and (op == "friends" or capability != "tet4-bag-v1"):
                raise ValueError("unsupported launcher capability")
            operation = {"register": self.register, "login": self.log_in,
                         "friends": self.show_ticket}[op]
            error = ("too many attempts, wait a minute" if len(failures) >= FAILED_LOGINS
                     else await operation(**request))
        except (ValueError, LookupError, TypeError, AttributeError):
            error = "bad request"
        if error:
            failures.append(time.monotonic())
            log.info("%s: %s", address, error)
            reply = dict(ok=False, error=error)
        else:
            ticket = request.get("ticket") or self.database.new_ticket(
                request["name"], shared_piece_bag=capability is not None)
            reply = dict(ok=True, ticket=ticket)
            if capability is not None:
                reply["launcher"] = capability
        writer.write(json.dumps(reply).encode() + b"\n")
        if not error and "ticket" in request:
            await self.friends.serve(request["name"], reader, writer)

    async def register(self, name: str, password: str, gender: str = "M") -> str | None:
        """What is wrong, if anything."""
        least, most = PASSWORD_LENGTH
        if not re.fullmatch(ACCOUNT_NAME, name):
            return "name: 3 to 12 of a-z, 0-9 and _"
        if not least <= len(password) <= most:
            return f"password: {least} to {most} characters"
        if gender not in ("M", "F"):
            return "gender: M or F"
        salt = secrets.token_bytes(16)
        hash = await asyncio.to_thread(hash_password, password, salt)
        return None if self.database.add_account(name, salt, hash, gender) else "name taken"

    async def log_in(self, name: str, password: str) -> str | None:
        """What is wrong, if anything. It takes as long for a name that does not exist."""
        salt, hash = self.database.password(name)
        tried = await asyncio.to_thread(hash_password, password, salt or bytes(16))
        return None if hmac.compare_digest(tried, hash or b"") else "wrong name or password"

    async def show_ticket(self, name: str, ticket: str) -> str | None:
        """What is wrong, if anything."""
        gender, _ = self.database.log_in(name, ticket)
        return None if gender else "log in again"
