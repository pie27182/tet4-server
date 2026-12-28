#!/usr/bin/env python3
"""Load test: many players log in to a running server, fill rooms of six and play.

    python3 -m tet4server --log-level WARNING &
    python3 tools/loadtest.py --players 300 --server $!

Each sends pieces, which the server passes to the whole room. The players run in processes of
their own, but on the same computer: with too many of them, the figures are theirs and not the
server's. It takes a new server: nobody else in its channels, no accounts left by another test.
"""
import argparse
import asyncio
import multiprocessing
import os
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import Player, PlayersTest  # noqa: E402

SEATS = 6
PIECE = "Room_OrderTypePolyMinoPutTetris"


def now() -> int:
    return time.monotonic_ns() // 1000 & 0xFFFFFFFF         # in µs, for a u32


async def fill_room(test: PlayersTest, number: int, channel: int) -> list[Player]:
    players = [await test.player(f"bot{number * SEATS + seat}", channel=channel)
               for seat in range(SEATS)]
    room = await players[0].create_room(limit=SEATS)
    for player in players[1:]:
        await player.join_room(room)
    players[0].room.say("Room_OrderTypeLetsGameStartTetris", teams=[0] * SEATS,
                        players=[player.name for player in players])
    for player in players:
        await player.room.hear("Room_OrderTypeLetsGameStartOkTetris")
    return players


async def stay(player: Player) -> None:
    """What a client does in the lobby meanwhile: it reads, and says that it is there."""
    said = time.monotonic()
    while await player.lobby.reader.read(1 << 16):
        if time.monotonic() > said + 10:
            player.lobby.say("Channel_DetectGhostToS", value=59)
            said = time.monotonic()
    raise EOFError(f"{player.name} was cut off")


async def play(player: Player, rate: float) -> None:
    while True:
        await asyncio.sleep(random.expovariate(rate))
        player.room.say(PIECE, _2=bytes(16), _4=now())


async def watch(player: Player, delays: list[int]) -> None:
    while True:
        piece = await player.room.hear(PIECE)
        delays.append(now() - piece._4 & 0xFFFFFFFF)


async def load(options, rooms: range, ready, results) -> None:
    """A process: some of the rooms."""
    test, players, tasks, delays = PlayersTest(), [], [], []
    test.host = options.host
    for number in rooms:
        for player in await fill_room(test, number, 1 + number % options.channels):
            players.append(player)
            tasks.append(asyncio.create_task(stay(player)))
    await asyncio.to_thread(ready.wait)
    for player in players:
        tasks += [asyncio.create_task(play(player, options.rate)),
                  asyncio.create_task(watch(player, delays))]
    done, _ = await asyncio.wait(tasks, timeout=options.seconds,
                                 return_when=asyncio.FIRST_COMPLETED)
    results.put(delays)
    for task in done:                   # none should be: something has failed
        task.result()


def run(*arguments) -> None:
    asyncio.run(load(*arguments))


def used(server: int) -> dict[int, float]:
    """The CPU time of each of the server's processes so far, in seconds."""
    children = Path(f"/proc/{server}/task/{server}/children").read_text().split()
    times = {pid: Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[11:13]
             for pid in [server, *map(int, children)]}
    return {pid: sum(map(int, each)) / os.sysconf("SC_CLK_TCK") for pid, each in times.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    add = parser.add_argument
    add("--host", default="127.0.0.1")
    add("--channels", type=int, default=1, help="spread the rooms over so many")
    add("--players", type=int, default=60, help="altogether; the rooms of a channel hold 600")
    add("--rate", type=float, default=2, help="pieces a second for each player")
    add("--seconds", type=float, default=20)
    add("--processes", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    add("--server", type=int, metavar="PID", help="show the CPU time of this process as well")
    options = parser.parse_args()
    count = min(options.processes, options.players // SEATS)
    context = multiprocessing.get_context("spawn")
    ready, results = context.Barrier(count + 1), context.Queue()
    begin = time.monotonic()
    for first in range(count):
        context.Process(target=run, daemon=True, args=(
            options, range(first, options.players // SEATS, count), ready, results)).start()
    ready.wait(120)
    print(f"{options.players // SEATS} rooms full after {time.monotonic() - begin:.1f} s")
    before = used(options.server) if options.server else {}
    delays = sum([results.get(timeout=options.seconds + 60) for _ in range(count)], [])
    after = used(options.server) if options.server else {}
    cuts = statistics.quantiles(delays, n=100)
    print(f"{len(delays) / options.seconds:.0f} pieces/s delivered, "
          f"half within {cuts[49] / 1000:.1f} ms, 99 % within {cuts[98] / 1000:.1f} ms")
    for pid in before:
        print(f"process {pid} took {before[pid]:.1f} s of CPU time to fill the rooms, then "
              f"{(after[pid] - before[pid]) / options.seconds:.0%} of a core")


if __name__ == "__main__":
    main()
