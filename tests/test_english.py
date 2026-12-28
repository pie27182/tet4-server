"""The English copy of the game (tools/english.py), made of small files of our own."""
import base64
import io
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
try:
    import captions
    import english
    from PIL import Image, ImageChops, ImageDraw
except ImportError as error:
    raise unittest.SkipTest(str(error)) from None


def korean(text: str) -> bytes:
    return text.encode("cp949") + b"\0"


def window(**texts: bytes) -> bytes:
    return b"".join(b'<String Name="%s"><StringItem Id="0" String="%s"/></String>\n' % (
        name.encode(), base64.b64encode(text)) for name, text in texts.items())


def program(code: bytes, data: bytes) -> bytes:
    """A program file of two sections, which run at 401000 and at 402000."""
    head = bytearray(0x400)
    struct.pack_into("<I", head, 0x3C, 0x80)
    struct.pack_into("<4sHH12xH", head, 0x80, b"PE", 0x14C, 2, 224)
    for at, value in ((52, 0x400000), (80, 0x3000), (136, 0x2100)):     # base, size, resources
        struct.pack_into("<I", head, 0x80 + at, value)
    for number, name in enumerate((b".text", b".rdata")):
        struct.pack_into("<8s4I", head, 0x80 + 248 + 40 * number,
                         name, 0x200, 0x1000 * number + 0x1000, 0x200, 0x200 * number + 0x400)
    return bytes(head) + code.ljust(0x200, b"\0") + data.ljust(0x200, b"\0")


class TextsTest(unittest.TestCase):
    def test_the_lists(self):
        names = "windows.txt", "shop.txt", "program.txt", "arriving.txt"
        for name in names:
            for texts in english.read(name, " = " if name == "arriving.txt" else " ").values():
                for text in texts.values():
                    self.assertTrue(text.isascii(), text)
        for folder in captions.read_captions(english.TEXTS / "pictures.txt").values():
            for caption in folder:
                self.assertTrue("".join(caption.texts).isascii(), caption)

    def test_a_window(self):
        old = window(title=korean("제목")[:-1], sample=korean("견본")[:-1], name=b"Tet4")
        self.assertEqual(english.translate_window(old, {"title": "Title", "name": "?"}),
                         window(title=b"Title", sample=b"", name=b"Tet4"))
        old = window(other=korean("기타")[:-1]).replace(b"A==", b"===")     # so in the game's files
        self.assertEqual(english.translate_window(old, {"other": "Other"}), window(other=b"Other"))

    def test_the_shop(self):
        old = """<ProductGroup><Code>PP0FT10003</Code><Name>플러스방장</Name>
            <TooltipBox_Tag>가격 #400/1500TP</TooltipBox_Tag>
            <Product><Code>PP0FT10003D001</Code><Name>1일</Name></Product>
            <Product><Code>PP0FT10003D030</Code><Name>30일</Name></Product></ProductGroup>"""
        new = english.translate_shop(old, {}, {"T10003": "Plus host"}, {})
        self.assertTrue(new.isascii(), new)
        for text in ("<Name>Plus host<", "<Name>1 day<", "<Name>30 days<", "#1 day / 30 days\\n",
                     "#400/1500TP<"):
            self.assertIn(text, new)


class ProgramTest(unittest.TestCase):
    def text(self, new: english.Program, address: int) -> bytes:
        at = new.place(address)
        return bytes(new.data[at:new.data.index(0, at)])

    def test_texts_of_the_program(self):
        code = b"\x68\x00\x20\x40\x00" + b"\xB8\x10\x20\x40\x00"        # push 402000; mov eax, 402010
        old = english.Program(program(code, korean("가나다라마").ljust(16, b"\0") + korean("바")))
        old.replace(0x402000, "Short")
        old.replace(0x402010, "Too long for the old place")
        new = english.Program(old.finish())
        self.assertEqual(new.data[0x400:0x405], code[:5])
        self.assertEqual(self.text(new, 0x402000), b"Short")
        address, = struct.unpack_from("<I", new.data, 0x406)
        self.assertEqual((address, len(new.sections)), (0x403000, 3))
        self.assertEqual(self.text(new, address), b"Too long for the old place")

    def test_a_string_table(self):
        strings = [""] * 16
        strings[3:5] = "셋", "넷"
        table = b"".join(struct.pack("<H", len(text)) + text.encode("utf-16-le")
                         for text in strings)
        data = bytes(0x100)                             # then the resources: 6 = tables of strings
        for number, to in (6, 0x80000018), (1, 0x80000030), (0x412, 0x48):
            data += struct.pack("<14xH2I", 1, number, to)
        data += struct.pack("<2I8x", 0x2100 + 0x58, len(table)) + table
        old = english.Program(program(b"", data))
        old.replace_strings({"4": "four"})
        new = english.Program(old.finish())
        address, size = struct.unpack_from("<2I", new.data, new.place(0x402100 + 0x48))
        at = new.place(0x400000 + address)
        strings[4] = "four"
        self.assertEqual(new.data[at:at + size], b"".join(
            struct.pack("<H", len(text)) + text.encode("utf-16-le") for text in strings))


class CaptionsTest(unittest.TestCase):
    AREA = 10, 4, 34, 16

    def setUp(self):
        self.old = Image.new("RGBA", (80, 20), "navy")              # a button with two states
        for left, colour in (10, "white"), (50, "yellow"):
            ImageDraw.Draw(self.old).rectangle((left + 2, 6, left + 20, 13), colour)

    def caption(self, *texts: str) -> list:
        return [captions.Caption("*", 2, 1, self.AREA, "", 0, list(texts))]

    def test_a_button(self):
        new = captions.paint(self.old, self.caption("OK"))
        self.assertIsNone(ImageChops.difference(
            new.crop((0, 0, 10, 20)), self.old.crop((0, 0, 10, 20))).getbbox())
        for left, colour in (10, (255, 255, 255, 255)), (50, (255, 255, 0, 255)):
            letters = captions.pixels(new.crop((left, 4, left + 24, 16)))
            self.assertIn(colour, letters)
            self.assertLess(letters.count(colour), 19 * 8 / 2)      # the bar is not there any more

    def test_only_wiped(self):
        new = captions.paint(self.old, self.caption(""))
        self.assertEqual(set(captions.pixels(new)), {(0, 0, 128, 255)})

    def test_what_is_behind_the_letters(self):
        shades = [Image.linear_gradient("L").resize((60, 60))] * 3
        plain = Image.merge("RGBA", shades + [Image.new("L", (60, 60), 255)])
        for plain in plain, plain.transpose(Image.Transpose.TRANSPOSE):
            ImageDraw.Draw(plain).rectangle((4, 20, 19, 40), "red")     # it touches the caption
            old = plain.copy()
            ImageDraw.Draw(old).rectangle((24, 26, 44, 34), "yellow")
            new = captions.paint(old, [captions.Caption("*", 1, 1, (20, 10, 52, 50), "", 0, [""])])
            for channel in ImageChops.difference(new, plain).split():
                self.assertLess(channel.getextrema()[1], 3)

    def test_an_animation(self):
        file = io.BytesIO()
        self.old.save(file, "PNG")
        frame = struct.pack("<I", len(file.getvalue())) + b"12345" + file.getvalue()
        new = captions.repaint_animation(
            b"head" + frame + frame + b"tail", lambda number: self.caption("") * number)
        self.assertTrue(new.startswith(b"head" + frame) and new.endswith(b"tail"))
        size, = struct.unpack_from("<I", new, 4 + len(frame))
        self.assertEqual(len(new), 4 + len(frame) + 9 + size + 4)
        Image.open(io.BytesIO(new[-4 - size:-4])).load()


class CopyTest(unittest.TestCase):
    def test_another_game(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "Tet4.exe").write_bytes(b"another version")
            with self.assertRaisesRegex(OSError, "There is no Tet4.exe of the original"):
                english.make_copy(Path(folder))


if __name__ == "__main__":
    unittest.main()
