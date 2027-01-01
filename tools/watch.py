"""What a player who sits a game out sees of it: the big field, with what it belongs to.

This Tet4.exe writes its player's field into a file while the player plays, and shows what another
file has of up to six players (docs/PROTOCOL.md, section 12). Between the two are the launchers and
the server (tet4server/friends.py).
"""
import contextlib
import os
import struct
from pathlib import Path

OWN, SHOWN = "observer-own.runtime.bin", "observer-frame.runtime.bin"
# mark, process, number, seat; field, piece, x, y, next, hold, items, how many, -, number
FIELD = struct.Struct("<4s3I200s16sii96s16s12sBxxxI")
PLAYER = struct.Struct("<32sBBBx200s96s16s12s")
PROFILE = struct.Struct("<32s64s64sII16sii")
SEATS, WIDTH, HEIGHT = 6, 10, 20
TILES = 67
GHOST, OUT = 128, 47            # added to the tile where the piece would land; a dead field's tile


def own_field(folder: Path, process: int) -> bytes | None:
    """The player's, if the file is this game's and whole."""
    with contextlib.suppress(OSError):
        field = (folder / OWN).read_bytes()
        if len(field) == FIELD.size:
            mark, writer, first, *_, last = FIELD.unpack(field)
            if mark == b"HOC2" and writer == process and first == last:
                return field
    return None


def show(folder: Path, process: int, game: dict, fields: dict[int, bytes]) -> None:
    """Give it to the game, which takes it away again two seconds after the last one."""
    new = folder / f"{SHOWN}.{process}"
    with contextlib.suppress(OSError):              # the game has the file open: the next time
        new.write_bytes(frame(process, game, fields))
        os.replace(new, folder / SHOWN)


def hide(folder: Path, process: int) -> None:
    with contextlib.suppress(OSError):
        if (folder / SHOWN).read_bytes()[4:8] == struct.pack("<I", process):
            (folder / SHOWN).unlink()


def frame(process: int, game: dict, fields: dict[int, bytes]) -> bytes:
    """game: the server's words, fields: the players' own by seat."""
    players, profiles = [], []
    for player in game["players"][:SEATS]:
        seat, out = player["seat"], player["out"]
        cells, piece, x, y, following, hold, items = bytes(200), bytes(16), 0, 0, b"", b"", b""
        if len(fields.get(seat, b"")) == FIELD.size:
            (_, _, _, _, cells, piece, x, y, following, hold, items, count, _) = FIELD.unpack(
                fields[seat])
            items = bytes(min(item, 22) + 1 for item in items[:count]) if game["items"] else b""
            cells, piece, following, hold = map(tiles, (cells, piece, following, hold))
            if out:
                cells, piece = bytes(OUT if cell else 0 for cell in cells), bytes(16)
            else:
                cells = with_piece(cells, piece, x, y)
        name = text(player["name"], 31)
        players.append(PLAYER.pack(text(f"{seat + 1}P {player['name']}{' · 탈락' * out}", 31), seat,
                                   out, player["place"], cells, following, hold, items))
        profiles.append(PROFILE.pack(name, text(player["title"], 63), text(player["rating"], 63),
                                     player["grade"], player["team"], piece, x, y))
    return (struct.pack("<4s3I", b"HOV2", process, game["game"], len(players))
            + b"".join(players).ljust(PLAYER.size * SEATS, b"\0")
            + b"".join(profiles).ljust(PROFILE.size * SEATS, b"\0"))


def tiles(cells: bytes) -> bytes:
    """It comes from another player's computer: the game knows no other tiles."""
    return bytes(cell if cell < TILES else 0 for cell in cells)


def text(words: str, size: int) -> bytes:
    """No half letters."""
    return words.encode("cp949", "replace")[:size].decode("cp949", "ignore").encode("cp949")


def with_piece(cells: bytes, piece: bytes, x: int, y: int) -> bytes:
    """The falling piece in the field, and where it would land."""
    squares = [(place % 4, place // 4, tile) for place, tile in enumerate(piece) if tile]

    def fits(down: int) -> bool:
        return all(0 <= x + right < WIDTH and down + below < HEIGHT
                   and (down + below < 0 or not cells[(down + below) * WIDTH + x + right])
                   for right, below, _ in squares)

    lowest, field = y, bytearray(cells)
    while squares and -HEIGHT <= lowest < HEIGHT and fits(lowest + 1):
        lowest += 1
    for top, added in (lowest, GHOST), (y, 0):
        for right, below, tile in squares:
            if 0 <= x + right < WIDTH and 0 <= top + below < HEIGHT:
                field[(top + below) * WIDTH + x + right] = tile + added
    return bytes(field)
