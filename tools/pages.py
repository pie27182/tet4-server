"""The web pages that the game opens: Hangame's site had them, to join a guild and to pay.

The game has their addresses from a file (docs/PROTOCOL.md, section 12). This writes one with
addresses on this computer, and answers there while the game runs.
"""
import asyncio
import contextlib
import html
import re
import secrets
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, quote

ENDING = "hgc3.cfg"             # what the game adds to the name of the file
PAGE = """<!doctype html>
<title>Tetris</title>
<style>
body { font: 16px/1.5 sans-serif; max-width: 32em; margin: 3em auto; padding: 0 1em }
input, button { font: inherit; padding: .3em .6em }
</style>
"""
REFILL = PAGE + "<p>Nothing here costs money. The shop takes TP, and you win those in games.</p>"
GUILD = """<h1>Your guild</h1>
<form method="post">
<input name="guild" value="%s" pattern="[A-Za-z0-9가-힣А-Яа-яЁё ]{2,20}"
       title="2 to 20 letters, digits and spaces">
<button>Save</button>
</form>
<p>%s</p>
"""
HELP = ("Everyone who enters the same name is in the same guild. Its members see each other on the "
        "tab Guild of the lobby and have a chat of their own there. Without a name you are in no "
        "guild.")
SAVED = "Saved. The game shows it when you start it the next time."


@contextlib.asynccontextmanager
async def web_pages(game: Path, join: Callable[[str], None]):
    """The name of the file, one for each game; join gets the guild that the player enters."""
    def answer(method: bytes, path: str, fields: dict[str, bytes]) -> tuple[str, bytes]:
        if path == f"/{secret}/log-in":         # where the game sends the browser first
            if not fields["nxtURL"].startswith(site.encode()):
                return "200 OK", REFILL.encode()
            return f"302 Found\r\nLocation: {quote(fields['nxtURL'], ':/?&=%')}", b""
        if path == f"/{secret}/name":           # with the address of the guild's mark: it has none
            return "200 OK", fields["guildid"] + f",{site}/mark".encode()
        if path != f"/{secret}/guild":
            return "404 Not Found", b""
        if method == b"POST":
            guild, words = fields.get("guild", b"").decode("utf-8", "replace").strip(), SAVED
            join(guild)
        else:
            guild, words = fields.get("guildid", b"").decode("cp949", "replace"), HELP
        return "200 OK", (PAGE + GUILD % (html.escape(guild), words)).encode()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(OSError, EOFError, LookupError), contextlib.closing(writer):
            head = await reader.readuntil(b"\r\n\r\n")
            size = re.search(rb"(?i)\ncontent-length: *(\d+)", head)
            form = await reader.readexactly(int(size[1])) if size else b""
            method, address, _ = head.split(b" ", 2)
            path, _, query = address.partition(b"?")
            fields = parse_qs((query + b"&" + form).decode("latin-1"), encoding="latin-1")
            status, text = answer(method, path.decode("latin-1"), {
                name: values[0].encode("latin-1") for name, values in fields.items()})
            writer.write(f"HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\n"
                         f"Content-Length: {len(text)}\r\nConnection: close\r\n\r\n".encode() + text)
            await writer.drain()

    secret = secrets.token_hex(8)               # so that no other page finds this one
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    site, name = f"http://127.0.0.1:{port}/{secret}", f"tet4server{port}"
    file = game / (name + ENDING)
    file.write_text(f"[URLs]\nids={site}/log-in\ngdhome={site}/guild\ngdurl={site}/guild\n"
                    f"gdtitle={site}/name?\n")
    try:
        yield name
    finally:
        server.close()
        file.unlink(missing_ok=True)
