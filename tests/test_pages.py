"""The pages for the game (tools/pages.py), as the game and the browser ask for them."""
import asyncio
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from pages import ENDING, web_pages


async def ask(address: str, form: bytes = b"") -> tuple[int, str, bytes]:
    """The status, where to go from here, and the text."""
    host, port, path = re.fullmatch(r"http://([\d.]+):(\d+)(/.*)", address).groups()
    reader, writer = await asyncio.open_connection(host, int(port))
    method = f"POST {path} HTTP/1.1\r\nContent-Length: {len(form)}" if form else f"GET {path} HTTP/1.1"
    writer.write(f"{method}\r\nHost: {host}\r\n\r\n".encode("latin-1") + form)
    head, _, text = (await reader.read()).partition(b"\r\n\r\n")
    writer.close()
    place = re.search(rb"Location: (.*?)\r?$", head, re.M)
    return int(head.split()[1]), place[1].decode() if place else "", text


class PagesTest(unittest.IsolatedAsyncioTestCase):
    async def test_guild_and_refill(self):
        with tempfile.TemporaryDirectory() as folder:
            joined = []
            async with web_pages(Path(folder), joined.append) as name:
                addresses = dict(re.findall(r"(\w+)=(.*)", (Path(folder) / (name + ENDING)).read_text()))
                own = addresses["gdurl"] + "?guildid=" + "올빼미단".encode("cp949").decode("latin-1")
                form = "&encgbn=Y&strmemberid=alice&strpassword=none&nxtURL=" + "".join(
                    f"%{byte:02x}" for byte in own.encode("latin-1"))
                status, place, _ = await ask(addresses["ids"], form.encode())
                self.assertEqual(status, 302)
                _, _, page = await ask(place)
                self.assertIn('value="올빼미단"', page.decode())
                _, _, page = await ask(addresses["gdhome"], b"guild=Night+Owls")
                self.assertIn("Saved", page.decode())
                _, _, page = await ask(addresses["gdhome"], b"guild=")
                self.assertEqual(joined, ["Night Owls", ""])

                _, _, text = await ask(addresses["gdtitle"] + "&guildid=Night%20Owls&gameid=TET4")
                name, mark = text.decode().split(",")
                self.assertEqual((name, (await ask(mark))[0]), ("Night Owls", 404))
                self.assertEqual((await ask(re.sub("/[^/]*/guild", "/guild", own)))[0], 404)

                refill = "?encgbn=Y&nxtURL=https://bill.hangame.com/pay/charge.nhn?CHNL=HG&install=N"
                status, _, page = await ask(addresses["ids"] + refill)
                self.assertEqual(status, 200)
                self.assertIn("Nothing here costs money", page.decode())
            self.assertEqual(list(Path(folder).iterdir()), [])
