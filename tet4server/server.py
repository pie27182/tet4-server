"""The server's start: options, processes and sockets.

Every channel is a process with two sockets, for its lobby and for its rooms. The first one also
has the sockets that lead players there. All that the processes share is the database.
"""
import argparse
import asyncio
import logging
import multiprocessing
import signal
import ssl
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from .accounts import Accounts
from .client import channel, front, game
from .client.codec import ProtocolError
from .client.players import ClientLobby, ports
from .database import Database
from .settings import ACCOUNTS_PORT, DIRECTORY_PORT, MAX_CHANNELS, ROLL_CALL, WEB_PORT
from .upgrade import upgrade
from .web import Door, forward

log = logging.getLogger("tet4")


def main(argv: list[str] | None = None) -> int:
    options = parse(argv)
    if options.db:
        upgrade(options.db)
    for number in range(2, options.channels + 1):
        multiprocessing.get_context("spawn").Process(target=run, args=(number, options),
                                                     daemon=True).start()
    return run(1, options)


def parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python3 -m tet4server",
                                     description="A server for Hangame's Tetris client Tet4.exe.")
    add = parser.add_argument
    add("--host", default="127.0.0.1", metavar="ADDRESS",
        help="listen here (default: %(default)s, for this computer only; 0.0.0.0: everywhere)")
    add("--public-host", metavar="ADDRESS",
        help="the address that players connect to (default: that of --host)")
    add("--db", type=Path, metavar="FILE",
        help="keep accounts and records in this file (default: forget them in the end)")
    add("--channels", type=int, default=1, metavar="N",
        help="channels, each with a lobby and a process of its own (default: 1; more need --db)")
    add("--web", type=Path, metavar="FOLDER",
        help="serve the browser client that is in this folder (default: none)")
    add("--web-port", type=int, default=WEB_PORT, metavar="PORT",
        help="the port for browsers, for all channels (default: %(default)s)")
    add("--tls-cert", type=Path, metavar="PEM",
        help="certificate for the account service and for browsers")
    add("--tls-key", type=Path, metavar="PEM", help="and its private key")
    add("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING"],
        help="DEBUG shows every message (default: %(default)s)")
    options = parser.parse_args(argv)
    if options.host == "0.0.0.0" and not options.public_host:
        parser.error("--host 0.0.0.0 needs --public-host")
    if bool(options.tls_cert) != bool(options.tls_key):
        parser.error("--tls-cert and --tls-key go together")
    if not 1 <= options.channels <= MAX_CHANNELS:
        parser.error(f"--channels: 1 to {MAX_CHANNELS}")
    if options.channels > 1 and not options.db:
        parser.error("--channels above 1 needs --db")
    if options.web and not (options.web / "index.html").is_file():
        parser.error(f"--web: there is no index.html in {options.web}")
    options.public_host = options.public_host or options.host
    return options


def run(number: int, options: argparse.Namespace) -> int:
    """A channel's process, until it is stopped."""
    logging.basicConfig(format=f"%(asctime)s %(levelname)s channel {number}: %(message)s")
    log.setLevel(options.log_level)
    try:
        asyncio.run(serve(number, options))
    except asyncio.CancelledError:
        log.info("stopped")
        return 0
    except OSError as error:
        log.error("%s", error)
    return 1


async def serve(number: int, options: argparse.Namespace) -> None:
    loop, stop = asyncio.get_running_loop(), asyncio.current_task().cancel
    for each in signal.SIGINT, signal.SIGTERM:
        signal.signal(each, lambda *_: loop.call_soon_threadsafe(stop))
    async with listening(number, options) as lobby:
        log.info("ready on %s", options.host)
        while True:
            await asyncio.sleep(ROLL_CALL)
            channel.call_the_roll(lobby)
            if number == 1 and len(multiprocessing.active_children()) < options.channels - 1:
                raise ChildProcessError("another channel has stopped")
            if number > 1 and not multiprocessing.parent_process().is_alive():
                return


@asynccontextmanager
async def listening(number: int, options: argparse.Namespace):
    """A channel's sockets are open; gives its lobby."""
    database = Database(options.db)
    database.clear(number)
    lobby = ClientLobby(number, database, options.public_host)
    channel_port, game_port = ports(number)
    services = {channel_port: partial(channel.serve, lobby), game_port: partial(game.serve, lobby)}
    if number == 1:
        services[DIRECTORY_PORT] = partial(front.serve, options.public_host, options.channels,
                                           database.counts)
        services[ACCOUNTS_PORT] = Accounts(database).serve
        if options.web:
            here = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(options.host, options.host)
            others = {port: partial(forward, here, port)
                      for other in range(2, options.channels + 1) for port in ports(other)}
            services[options.web_port] = Door(options.web, services | others).serve
    servers = [await asyncio.start_server(
        partial(guard, service), options.host, port,
        ssl=certificate(options) if port in (ACCOUNTS_PORT, options.web_port) else None)
        for port, service in services.items()]
    try:
        yield lobby
    finally:
        for server in servers:
            server.close()
        await channel.close(lobby)
        for player in lobby.players.values():
            player.game = None                  # no more news of rooms
        lobby.players.clear()
        database.clear(number)
        database.db.close()


def certificate(options: argparse.Namespace) -> ssl.SSLContext | None:
    if options.tls_cert is None:
        return None
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(options.tls_cert, options.tls_key)
    return context


async def guard(service, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """One connection, whatever comes through it."""
    address = writer.get_extra_info("peername")[0]
    try:
        await service(reader, writer)
    except (EOFError, OSError, asyncio.TimeoutError):
        pass                                    # it has gone
    except ProtocolError as error:
        log.info("%s: %s", address, error)
    except Exception:
        log.exception("%s", address)
    finally:
        writer.close()
