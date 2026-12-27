"""Paints English captions over the Korean ones in the game's pictures.

What a caption says and where it is comes from english/pictures.txt, all else from the caption that
was there: the colours of the letters and their outline, the size and the height. So a button needs
one line for all its states: normal, off, under the mouse and pressed.
"""
import functools
import io
import re
import struct
import textwrap
from fnmatch import fnmatchcase
from pathlib import Path
from typing import NamedTuple

try:
    from PIL import Image, ImageDraw, ImageFont, ImageSequence
    ImageFont.load_default(12)          # with a size since 10.1
except (ImportError, TypeError):
    raise ImportError("The English copy needs Pillow 10.1 or newer: "
                      "python3 -m pip install pillow") from None

PNG = b"\x89PNG\r\n\x1a\n"


class Caption(NamedTuple):
    picture: str
    columns: int
    rows: int
    area: tuple[int, ...]
    flags: str
    size: float
    texts: list[str]


def read_captions(file: Path) -> dict[str, list[Caption]]:
    """Those of each folder. The head of pictures.txt explains the lines."""
    folders = {}
    for line in file.read_text("utf-8").replace("\n|", "|").splitlines():
        if line.startswith("["):
            captions = folders.setdefault(line[1:-1], [])
        elif line and not line.startswith("#"):
            picture, columns, rows, area, flags, size, left, text = re.fullmatch(
                r"(\S+) (\d+)(?:x(\d+))? ([\d,]+)(\S*)(?: @(\S+))?(?: (<?)(.*))?", line).groups()
            captions.append(Caption(
                picture, int(columns), int(rows or 1), tuple(map(int, area.split(","))),
                "left" * bool(left) + flags, float(size or 0),
                (text or "").replace("\\n", "\n").split("|")))
    return folders


# ---- The old caption --------------------------------------------------------------------

def wiped(picture: Image.Image, area: tuple, flags: str) -> Image.Image:
    """The area without its caption: each row fades from its left neighbour to its right one."""
    left, top, right, bottom = area
    if flat := re.search(r"#\w+", flags):
        return Image.new("RGBA", (right - left, bottom - top), flat[0])
    first, last = left - 1, right
    if "<" in flags:
        last = first
    elif ">" in flags:
        first = last
    ends = Image.new("RGBA", (2, bottom - top))
    for number, column in enumerate((first, last)):
        ends.paste(picture.crop((column, top, column + 1, bottom)), (number, 0))
    return ends.resize((right - left, bottom - top), Image.Resampling.BILINEAR)


def pixels(picture: Image.Image) -> list[tuple[int, ...]]:
    return list(zip(*[iter(picture.tobytes())] * len(picture.getbands())))


def letters(old: Image.Image, new: Image.Image, flags: str):
    """The colour of the old caption, that of its outline or None, its first and its last row."""
    grey = Image.new("RGBA", old.size, "grey")
    pairs = zip(*(pixels(Image.alpha_composite(grey, each).convert("RGB")) for each in (old, new)))
    change = [(max if sum(was) > sum(now) else min)(a - b for a, b in zip(was, now))
              for was, now in pairs]
    most = max(map(abs, change))
    if most < 12:
        return None
    colours, found = pixels(old), []
    for sign in 1, -1:                      # what is lighter than the background, what is darker
        strongest = max(size * sign for size in change)
        places = [place for place, size in enumerate(change)
                  if strongest > .2 * most and size * sign > .4 * strongest]
        strong = sorted((colours[place] for place in places
                         if change[place] * sign > .75 * strongest), key=sum)
        found.append((places, strong and strong[len(strong) // 2]))
    (ink, colour), (outline, around) = found
    if "-" in flags or "+" not in flags and len(ink) < .25 * len(outline):
        (outline, around), (ink, colour) = found
    return (colour, around if len(outline) > .3 * len(ink) else None,
            ink[0] // old.width, ink[-1] // old.width + 1)


# ---- The new caption --------------------------------------------------------------------

@functools.cache
def font(size: float) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size)


def spread(line: str, size: float, around: int) -> list[float]:
    """Where the letters begin, and at last where they end, four times as large as they become."""
    places = [4 * around + 4]
    for letter in line:
        places.append(places[-1] + font(4 * size).getlength(letter) + 1 + size / 15)
    return places


def written(line: str, size: float, colour: tuple, around: int) -> tuple[Image.Image, int]:
    """A line of text, and the row of its feet."""
    places, feet = spread(line, size, around), round(size) + 2
    picture = Image.new("RGBA", (int(places[-1]) + 4 * around + 4, 4 * feet + int(2 * size)),
                        colour[:3] + (0,))
    draw = ImageDraw.Draw(picture)
    for letter, place in zip(line, places):
        draw.text((place, 4 * feet), letter, colour, font(4 * size), "ls",
                  stroke_width=round(1 + size / 15) + 4 * around)
    return picture.reduce(4), feet


def write(picture: Image.Image, area: tuple, text: str, flags: str, given: float) -> float:
    """Replace a caption; returns the size of its letters."""
    old, new = picture.crop(area), wiped(picture, area, flags)
    if text and (found := letters(old, new, flags)):
        colour, outline, top, bottom = found
        lines, around = text.split("\n"), int(bool(outline))
        size = given or 1.12 * (bottom - top) / len(lines)
        if 10 < size < 15.5 and not given:
            size = 12
        while size > 7 and max(int(spread(line, size, around)[-1]) + 4 * around + 7
                               for line in lines) // 4 > new.width + 1:
            size -= .25
        if "=" in flags:
            top = new.height / 2 - .6 * size * len(lines)
            bottom = new.height - top
        for number, line in enumerate(lines):
            middle = top + (bottom - top) / len(lines) * (number + .5)
            for ink, stroke in [(outline, 1)] * around + [(colour, 0)]:
                image, feet = written(line, size, ink, stroke)
                left = around - stroke if "left" in flags else (new.width - image.width) // 2
                layer = Image.new("RGBA", new.size, ink[:3] + (0,))
                layer.paste(image, (left, round(middle + .34 * size - feet)))
                new.alpha_composite(layer)
        given = size
    picture.paste(new, area)
    return given


def paint(picture: Image.Image, captions: list[Caption]) -> Image.Image:
    picture = picture.convert("RGBA")
    for caption in captions:
        width, height = picture.width // caption.columns, picture.height // caption.rows
        count, before = caption.columns * caption.rows, None
        for number in range(count):
            text = caption.texts[number * len(caption.texts) // count]
            if text != before:              # the states of a button keep the size of the first one
                size, before = caption.size, text
            if text or len(caption.texts) == 1:
                x, y = number % caption.columns * width, number // caption.columns * height
                left, top, right, bottom = caption.area
                size = write(picture, (x + left, y + top, x + right, y + bottom), text,
                             caption.flags, size)
    return picture


# ---- Files ------------------------------------------------------------------------------

def repaint(data: bytes, captions) -> bytes:
    """A picture file, in the format that it had. `captions` gives those of a picture in it."""
    picture, file = Image.open(io.BytesIO(data)), io.BytesIO()
    if picture.format == "GIF":
        frames, times = [], []
        for number, frame in enumerate(ImageSequence.Iterator(picture)):
            times.append(frame.info.get("duration", 0))
            frames.append(paint(frame, captions(number)))
            frames[-1].putalpha(frames[-1].getchannel("A").point(lambda a: 255 * (a > 127)))
        frames[0].save(file, "GIF", save_all=True, append_images=frames[1:], duration=times,
                       loop=0, disposal=1)
    else:
        mode = "RGB" if picture.mode == "P" else picture.mode
        paint(picture, captions(0)).convert(mode).save(file, picture.format, quality=95)
    return file.getvalue()


def repaint_animation(data: bytes, captions) -> bytes:
    """A .hsv file. It holds PNG files, each with its length 9 bytes before it."""
    new, end, number = b"", 0, 0
    while (start := data.find(PNG, end)) >= 0:
        size, = struct.unpack_from("<I", data, start - 9)
        picture = data[start:start + size]
        if mine := captions(number):
            picture = repaint(picture, lambda _: mine)
        new += data[end:start - 9] + struct.pack("<I", len(picture)) + data[start - 5:start]
        new += picture
        end, number = start + size, number + 1
    return new + data[end:]


def on_two_lines(name: str) -> str:
    return next("\n".join(lines) for width in range(1, len(name) + 1)
                if len(lines := textwrap.wrap(name, width, break_long_words=False)) < 3)


def repaint_all(game: Path, texts: Path, products: dict[str, str]) -> None:
    """The text "*" stands for the name of the product that has the icon."""
    for folder, captions in read_captions(texts).items():
        for file in (game / folder).iterdir():
            def mine(number: int) -> list[Caption]:
                return [caption._replace(texts=[on_two_lines(products[file.stem])])
                        if caption.texts == ["*"] else caption for caption in captions
                        if fnmatchcase(file.name, caption.picture)
                        or fnmatchcase(f"{file.name}/{number}", caption.picture)]

            if file.suffix == ".hsv":
                file.write_bytes(repaint_animation(file.read_bytes(), mine))
            elif mine(0):
                file.write_bytes(repaint(file.read_bytes(), mine))
