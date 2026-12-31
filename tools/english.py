#!/usr/bin/env python3
"""Makes an English copy of your Hangame Tetris 1.3.4, in a new folder beside it.

The original stays as it is. All English words, and where they go, are in the folder `english`.
"""
import argparse
import base64
import hashlib
import re
import shutil
import struct
import sys
from pathlib import Path

from client import ORIGINAL, machine_code

TEXTS = Path(__file__).with_name("english")


def read(name: str, between: str = " ") -> dict[str, dict[str, str]]:
    """The sections of a text file: for each its lines, a key and a text."""
    sections = {}
    for line in (TEXTS / name).read_text("utf-8").splitlines():
        if line.startswith("["):
            section = sections.setdefault(line[1:-1], {})
        elif line and not line.startswith("#"):
            key, _, text = line.partition(between)
            section[key] = text.replace("\\n", "\n").replace("\\s", " ")
    return sections


# ---- Windows ----------------------------------------------------------------------------

def translate_window(xml: bytes, texts: dict[str, str]) -> bytes:
    def translate(match) -> bytes:
        start, name, old = match.groups()
        old = old.rstrip(b"=")
        old += b"A" * (len(old) % 4 == 1)               # the game's editor wrote it as "=", too
        if base64.b64decode(old + b"==").isascii():
            return match[0]
        return start + base64.b64encode(texts.get(name.decode(), "").encode("cp949"))

    return re.sub(rb'(<String Name="(\w+)"(?:(?!<String ).)*?<StringItem [^>]*?String=")([^"]*)',
                  translate, xml, flags=re.DOTALL)


# ---- The shop ---------------------------------------------------------------------------

def period(product: str) -> str:
    """That of a product, by the end of its code: D030 is 30 days."""
    kind, number = product[-4], int(product[-3:])
    if not number:
        return "for ever"
    return f"{number} {dict(D='day', H='hour', C='use')[kind]}{'s' * (number > 1)}"


def translate_shop(xml: str, messages: dict, names: dict, descriptions: dict) -> str:
    products = re.findall(r"<Product>\s*<Code>(\w+)", xml)

    def translate(match) -> str:
        """The part of an item (T...), of a product or of a group of products (P...)."""
        code = match[1]
        item = code if code.startswith("T") else code[4:10]
        name = names.get(code) or names.get(item)
        description = descriptions.get(code) or descriptions.get(item, "")
        periods = [period(product) for product in products if product.startswith(code)]
        if kind := dict(T2="Emblem", T3="Title").get(item[:2]):
            name = f"({kind}){name}" if code == item else f"[{kind}] {name}"
            description = f"{description}\nLasts {', '.join(periods)}."
        if len(code) == 14:
            name = period(code)
        tooltip = f"@S:11,B:false,C:707070#{name}"
        if price := re.search(r"#([\dTP/]+)</TooltipBox_Tag>", match[0]):
            tooltip += (f"\n@C:707070#* Period: @C:FF7B27#{' / '.join(periods)}"
                        f"\n@C:707070#* Price: @C:FF7B27#{price[1]}")
        texts = {**messages, "Name": name, "TooltipBox_Tag": tooltip,
                 "Description_Tag": "@S:11,B:false,C:707070#" + description.strip(),
                 "BuyInfoCheckMsg": f"It lasts {', '.join(periods)} from now on."}
        return re.sub(r"<(\w+)>([^<]+)<", lambda text: text[0] if text[2].isascii() else
                      f"<{text[1]}>{texts[text[1]]}<".replace("\n", "\\n"), match[0])

    return re.sub(r"<Code>(\w+)</Code>.*?(?=<Code>|\Z)", translate, xml, flags=re.DOTALL)


# ---- Programs ---------------------------------------------------------------------------

class Program:
    """A program file, and a new section at its end for the texts that need more room."""

    def __init__(self, data: bytes):
        self.data, self.added = bytearray(data), bytearray()
        self.header, = struct.unpack_from("<I", data, 0x3C)
        count, options = struct.unpack_from("<H12xH", data, self.header + 6)
        self.base, = struct.unpack_from("<I", data, self.header + 52)
        self.size, = struct.unpack_from("<I", data, self.header + 80)
        self.table = self.header + 24 + options
        self.sections = [struct.unpack_from("<8x4I", data, self.table + 40 * number)
                         for number in range(count)]

    def place(self, address: int) -> int:
        """Where in the file the byte is that has this address in the running program."""
        offset = address - self.base
        for size, start, _, raw in self.sections:
            if start <= offset < start + size:
                return raw + offset - start
        raise ValueError(f"{address:x} is not in the program")

    def address(self, place: int) -> int:
        """The opposite of place()."""
        for size, start, raw_size, raw in self.sections:
            if raw <= place < raw + raw_size:
                return self.base + start + place - raw
        raise ValueError(f"{place:x} is not in the program")

    def add(self, data: bytes) -> int:
        """The address of the new data."""
        self.added += data
        return self.base + self.size + len(self.added) - len(data)

    def call(self, at: int, size: int, code: bytes) -> None:
        """Adds this code, and calls it in the place of so many bytes of the program."""
        distance = self.add(code) - self.address(at) - 5
        self.data[at:at + size] = (b"\xE8" + struct.pack("<i", distance)).ljust(size, b"\x90")

    def replace(self, address: int, text: str) -> None:
        new, at = text.encode("cp949") + b"\0", self.place(address)
        if address < self.base + self.sections[1][1]:       # not a text, but code that uses one
            struct.pack_into("<I", self.data, at, self.add(new))
            return
        room = self.data.index(b"\0", at) + 1 - at
        if len(new) <= room:
            self.data[at:at + room] = new.ljust(room, b"\0")
        else:
            old, new = struct.pack("<I", address), struct.pack("<I", self.add(new))
            self.data[:] = re.sub(rb"([\x68\xB8-\xBF])" + re.escape(old),    # push or mov
                                  lambda code: code[1] + new, self.data)

    def replace_strings(self, texts: dict[str, str]) -> None:
        """In the program's string tables, blocks of 16 texts with their lengths."""
        resources = self.place(self.base + struct.unpack_from("<I", self.data,
                                                              self.header + 136)[0])

        def entries(at: int) -> dict[int, int]:
            count = sum(struct.unpack_from("<2H", self.data, at + 12))
            return {number: resources + (to & 0x7FFFFFFF) for number, to in struct.iter_unpack(
                "<2I", self.data[at + 16:at + 16 + 8 * count])}

        for block, languages in entries(entries(resources)[6]).items():
            for entry in entries(languages).values():
                at = self.place(self.base + struct.unpack_from("<I", self.data, entry)[0])
                new = b""
                for number in range(16 * block - 16, 16 * block):
                    length, = struct.unpack_from("<H", self.data, at)
                    text = self.data[at + 2:at + 2 + 2 * length]
                    at += 2 + 2 * length
                    if str(number) in texts:
                        text = texts[str(number)].encode("utf-16-le")
                    new += struct.pack("<H", len(text) // 2) + text
                struct.pack_into("<2I", self.data, entry, self.add(new) - self.base, len(new))

    def finish(self, section: bytes = b".english", flags: int = 0xE0000060) -> bytes:
        if not self.added:
            return bytes(self.data)
        self.added += bytes(-len(self.added) % 0x1000)
        size, count = len(self.added), len(self.sections)
        struct.pack_into("<8s4I12xI", self.data, self.table + 40 * count,
                         section, size, self.size, size, len(self.data), flags)
        struct.pack_into("<H", self.data, self.header + 6, count + 1)
        struct.pack_into("<I", self.data, self.header + 80, self.size + size)
        return bytes(self.data + self.added)


# ---- Texts that arrive while the game runs ----------------------------------------------

def translate_arriving(program: Program, texts: dict[str, str]) -> None:
    """Those from the server and from the lists of maps, when the game draws them.

    Three programs draw texts, and each has the same function that turns them into Unicode first,
    the names of fonts too. Now look_up.asm is called at its beginning. The table: for each text the
    length of the Korean one, the Korean one, the English one and a zero, the longest texts first.
    """
    table = bytes(4096)                                          # room for the new text
    for text in sorted(texts, key=len, reverse=True):
        korean = text.encode("cp949")
        table += bytes([len(korean)]) + korean + texts[text].encode("cp949") + b"\0"
    table += b"\0"
    beginning = bytes.fromhex("558BEC535657 8B75088B7D0C 85FF0F84")
    program.call(program.data.index(beginning) + 6, 6,           # the two instructions "mov"
                 b"\xE8" + struct.pack("<I", len(table)) + table
                 + machine_code(TEXTS / "look_up.asm"))
    # Fonts: a little larger (inc [ebp+8]), and Western instead of Korean ones (push 0).
    program.data = program.data.replace(
        bytes.fromhex("837D28010F870A000000 6881000000E903000000 FF7528"),
        b"\xFF\x45\x08\x6A\x00".ljust(23, b"\x90"))


def break_lines_at_blanks(program: Program) -> None:
    """In text windows, the chat too: there a line ended after any letter."""
    for place in list(re.finditer(rb"\x2B\xC3\x50\x53(\x8D\x44\x24.)\x50\x8B\xCE\xFF\x15",
                                  program.data, re.DOTALL)):
        program.call(place.start(), 8,
                     machine_code(TEXTS / "line_break.asm") + place[1] + b"\xFF\xE7")


# ---- The copy ---------------------------------------------------------------------------

def translate(game: Path) -> None:
    """All files of a copy of the game."""
    import captions

    for pattern, texts in read("windows.txt").items():
        for file in game.glob(pattern.replace("[", "[[]")):
            file.write_bytes(translate_window(file.read_bytes(), texts))

    file, shop = game / "Tet4/Shop/Data/ShopDataList.xml", read("shop.txt")
    xml = file.read_bytes().decode("cp949")
    file.write_bytes(translate_shop(xml, **shop).encode("cp949"))
    icons = {icon: shop["names"].get(code) for code, icon in re.findall(
        r"<ProductGroup>\s*<Code>\w{4}(\w+)<.*?<IconFile>(\w+)", xml, re.DOTALL)}
    captions.repaint_all(game, TEXTS / "pictures.txt", icons)

    arriving, = read("arriving.txt", " = ").values()
    arriving = {name: shop["names"][code] for code, name in re.findall(     # emblems and titles
        r"<Code>(T[23]\d+)</Code>\s*<Name>\(\w+\)([가-힣][^<]*)", xml)} | arriving
    programs = {}
    for section, texts in read("program.txt").items():
        name = section.removeprefix("strings of ")
        program = programs.setdefault(name, Program((game / name).read_bytes()))
        if name != section:
            program.replace_strings(texts)
        else:
            for address, text in texts.items():
                program.replace(int(address, 16), text)
    words = {text: arriving[text] for text in arriving if len(text) > 1}
    for name in "Tet4.exe", "neon9.dll", "HanVM3d.dll":
        program = programs.setdefault(name, Program((game / name).read_bytes()))
        # Labels are drawn by the last one; the chat is not, and comes letter by letter.
        translate_arriving(program, arriving if name == "HanVM3d.dll" else words)
    break_lines_at_blanks(programs["HanVM3d.dll"])
    for name, program in programs.items():
        (game / name).write_bytes(program.finish())


def make_copy(game: Path) -> Path:
    game = game.expanduser().resolve()
    try:
        original = hashlib.sha256((game / "Tet4.exe").read_bytes()).hexdigest() == ORIGINAL
    except OSError:
        original = False
    if not original:
        raise FileNotFoundError(
            f"There is no Tet4.exe of the original Hangame Tetris 1.3.4 in {game}.")
    copy = game.with_name(game.name + "-english")
    shutil.copytree(game, copy, dirs_exist_ok=True, copy_function=shutil.copyfile)
    translate(copy)
    return copy


def main() -> int:
    parser = argparse.ArgumentParser(description="Makes an English copy of the original game.")
    parser.add_argument("game", metavar="GAME_FOLDER", type=Path,
                        help="the folder of the original Hangame Tetris 1.3.4")
    try:
        print(f"The English copy is in {make_copy(parser.parse_args().game)}.")
        return 0
    except OSError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
