"""The client's messages as bytes and back, by the table in messages.txt.

    pack("Shop_GetPointInfoToC", kind="TP", amount=9250)    a Message to send
    message.fields().kind                                   a field of one that came
"""
import struct
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

U32 = struct.Struct(">I")


class ProtocolError(Exception):
    """The client sent something that it never should."""


class Message(NamedTuple):
    layer: int | None           # the slot of a batch it goes into; None: a plain frame
    body: bytes                 # the message ID and the fields

    @property
    def layout(self) -> "Layout | None":
        return MESSAGES.get((self.layer, self.body[:4]))

    @property
    def name(self) -> str:
        return self.layout.name if self.layout else ""

    def fields(self) -> SimpleNamespace:
        return self.layout.unpack(self.body, 4)[0]

    def __str__(self) -> str:
        """For the log, which must not have the ticket of a login."""
        if not self.layout:
            return f"unknown message, layer {self.layer}: {self.body.hex()}"
        fields = vars(self.fields()).items()
        return " ".join([self.name, *(f"{name}={value!r}" for name, value in fields
                                      if value and name != "ticket")])


def pack(name: str, /, **fields) -> Message:
    """The message with these fields; those left out are zero or empty."""
    layout = LAYOUTS[name]
    return Message(layout.layer, layout.id + layout.pack(fields))


# The types of fields. Each packs a value; unpacks one from a place in the data, and says
# where the next begins; and knows what stands for a field that is left out.

class Number:
    zero = int

    def __init__(self, code: str):
        self.format = struct.Struct(">" + code)
        self.pack = self.format.pack
        self.empty = bytes(self.format.size)

    def unpack(self, data: bytes, at: int):
        end = at + self.format.size
        if end > len(data):
            raise ProtocolError("a message ends inside a number")
        return self.format.unpack_from(data, at)[0], end


class Text:
    zero = str
    empty = bytes(4)

    def pack(self, value: str) -> bytes:
        text = value.encode("cp949", "surrogateescape")
        return U32.pack(len(text)) + text

    def unpack(self, data: bytes, at: int):
        at, end = _extent(data, at)
        return data[at:end].decode("cp949", "surrogateescape"), end


class List:
    zero = list
    empty = bytes(4)

    def __init__(self, element):
        self.element = element

    def pack(self, values) -> bytes:
        return U32.pack(len(values)) + b"".join(map(self.element.pack, values))

    def unpack(self, data: bytes, at: int):
        start, end = _extent(data, at)
        values, at = [], start
        for _ in range(end - start):
            value, at = self.element.unpack(data, at)
            values.append(value)
        return values, at


class Board:
    """A field of 20 rows and 10 columns, a byte for each cell."""
    empty = bytes(200)

    def zero(self) -> bytes:
        return self.empty

    def pack(self, cells: bytes) -> bytes:
        return cells

    def unpack(self, data: bytes, at: int):
        return data[at:at + 200], at + 200


def _extent(data: bytes, at: int) -> tuple[int, int]:
    """Where a text begins and ends, or a list whose elements were bytes."""
    size, at = TYPES["u32"].unpack(data, at)
    if size > len(data) - at:
        raise ProtocolError("a message ends inside a text or a list")
    return at, at + size


class Layout:
    """A message or a structure: its fields in the order of the wire."""

    def __init__(self, name: str, id: str = "0", layer: str = "-", relay: str = ""):
        self.name = name
        self.id = U32.pack(int(id, 16))
        self.layer = None if layer == "-" else int(layer)
        self.relay = bool(relay)
        self.types: dict[str, str] = {}

    @cached_property
    def fields(self) -> dict:
        return {name: _type(type) for name, type in self.types.items()}

    @cached_property
    def empty(self) -> bytes:
        return b"".join(type.empty for type in self.fields.values())

    def zero(self) -> SimpleNamespace:
        return self.unpack(b"", 0)[0]

    def pack(self, values) -> bytes:
        if not isinstance(values, dict):
            values = vars(values)
        if not values.keys() <= self.fields.keys():
            raise KeyError(f"{self.name} has no {values.keys() - self.fields.keys()}")
        return b"".join([type.pack(values[name]) if name in values else type.empty
                         for name, type in self.fields.items()])

    def unpack(self, data: bytes, at: int):
        values = SimpleNamespace()
        for name, type in self.fields.items():
            if at == len(data):             # the client leaves out the last ones of some
                value = type.zero()
            else:
                value, at = type.unpack(data, at)
            setattr(values, name, value)
        return values, at


TYPES = {"u8": Number("B"), "u16": Number("H"), "u32": Number("I"), "u64": Number("Q"),
         "i32": Number("i"), "i64": Number("q"), "f32": Number("f"), "str": Text(),
         "board": Board()}


def _type(name: str):
    return List(_type(name[1:-1])) if name[0] == "[" else TYPES.get(name) or LAYOUTS[name]


def _read(table: str) -> dict[str, Layout]:
    layouts, layout = {}, None
    for line in table.splitlines():
        words = line.partition("#")[0].split()
        if words and not line[0].isspace():
            layout = layouts[words[0]] = Layout(*words)
        else:
            for word in words:
                name, _, type = word.rpartition(":")
                layout.types[name or f"_{len(layout.types)}"] = type
    return layouts


TABLE = Path(__file__).with_name("messages.txt")
LAYOUTS = _read(TABLE.read_text("utf-8"))
MESSAGES = {(layout.layer, layout.id): layout for layout in LAYOUTS.values() if any(layout.id)}
