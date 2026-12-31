#!/usr/bin/env python3
"""Tet4 Launcher: logs in to a Tet4 server and starts your copy of the original game.

It needs the folder of the original Hangame Tetris 1.3.4 for assets and runtime files.
Shared pieces run from a temporary executable in that folder; english.py makes an English copy.
Settings are in %LOCALAPPDATA%\\Tet4 on Windows and in ~/.local/share/tet4 elsewhere.
"""
import argparse
import asyncio
import getpass
import hashlib
import json
import os
import queue
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

try:
    import keyring
except ImportError:             # passwords are not remembered then
    keyring = None

DEFAULT_SERVER = "tet4server.duckdns.org"
ACCOUNTS_PORT, DIRECTORY_PORT = 10455, 15000        # of every server

WINDOWS = os.name == "nt"
if WINDOWS:
    FOLDER = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Tet4"
else:
    FOLDER = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "tet4"
WINE = {"WINEDEBUG": "-all", **os.environ, "LANG": "ko_KR.UTF-8", "LC_ALL": "ko_KR.UTF-8"}


class LaunchError(Exception):
    """Something that the player has to put right; the message says what."""


class WrongPassword(LaunchError):
    pass


# ---- The game ---------------------------------------------------------------------------

ORIGINAL = "722d91223ae28d89c4740420544fc4f372bf13b41e3bce5a139c793054407b8f"  # Tet4.exe 1.3.4


def check_game(folder: str) -> Path:
    game = Path(folder).expanduser().resolve()
    try:
        exe = (game / "Tet4.exe").read_bytes()
    except OSError:
        raise LaunchError(f"There is no Tet4.exe in {game}. Choose the game's folder.") from None
    english = b".english" in exe[:4096]         # a section that english.py adds
    if hashlib.sha256(exe).hexdigest() != ORIGINAL and not english:
        raise LaunchError(f"The Tet4.exe in {game} is not the one of Hangame Tetris 1.3.4.")
    return game


def start_string(server: str, account: str, ticket: str, addresses: str) -> str:
    """What the game is started with (docs/PROTOCOL.md, section 1)."""
    fields = {"k22e": "TET4", "k140e": "0015A", "k60e": "Tetris", "k3e": account, "k300e": ticket,
              "k10e": "31", "k11e": "M", "k31e": "0", "k87e": "hgc", "k126e": addresses,
              "k111e": "none", "k37e": "", "p139": "1"}
    return f"metp://{server}:{DIRECTORY_PORT}//go/go;" + "&".join(
        f"{key}:{len(value)}={value}" for key, value in fields.items())


def start_game(game: Path, argument: str, executable: Path | None = None) -> subprocess.Popen:
    """Start the game, under Wine outside Windows. Fails if it ends at once."""
    executable = executable or game / "Tet4.exe"
    if WINDOWS:
        command = [str(executable), argument]
        options = dict(creationflags=subprocess.DETACHED_PROCESS
                       | subprocess.CREATE_NEW_PROCESS_GROUP)
    elif shutil.which("wine"):
        command = ["wine", executable.name, argument]
        options = dict(start_new_session=True, env=WINE)
    else:
        raise LaunchError("The game needs Wine here: install it first.")
    with open(FOLDER / "game.log", "ab") as log:
        process = subprocess.Popen(command, cwd=game, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=log, **options)
    time.sleep(2)
    if process.poll():
        raise LaunchError(f"The game stopped at once. Its log is {log.name}.")
    return process


def machine_code(listing: Path) -> bytes:
    """The bytes on the left of a listing in assembler."""
    return bytes.fromhex("".join(line.split()[0] for line in listing.read_text().splitlines()
                                 if line and line[0] != ";"))


# ---- Keys and speed -----------------------------------------------------------------------
#
# The game reads controls.runtime.bin when it starts: "HTC2", version 1, DAS, ARR, an action
# for each of the 256 DirectInput scan codes, SDF. 0 switches a key off, and 0xFF leaves it to
# the game, whose own keys these are.

KEYS = {        # name: scan code
    **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (
        0x1E, 0x30, 0x2E, 0x20, 0x12, 0x21, 0x22, 0x23, 0x17, 0x24, 0x25, 0x26, 0x32,
        0x31, 0x18, 0x19, 0x10, 0x13, 0x1F, 0x14, 0x16, 0x2F, 0x11, 0x2D, 0x15, 0x2C))),
    **dict(zip("1234567890", range(0x02, 0x0C))),
    "Left": 0xCB, "Right": 0xCD, "Up": 0xC8, "Down": 0xD0, "Space": 0x39,
    "LShift": 0x2A, "RShift": 0x36, "LControl": 0x1D, "RControl": 0x9D,
    "Home": 0xC7, "End": 0xCF, "PageUp": 0xC9, "PageDown": 0xD1, "Insert": 0xD2,
    "Delete": 0xD3, "CapsLock": 0x3A, "Backspace": 0x0E, "Grave": 0x29, "Minus": 0x0C,
    "Equals": 0x0D, "LeftBracket": 0x1A, "RightBracket": 0x1B, "Backslash": 0x2B,
    "Semicolon": 0x27, "Quote": 0x28, "Comma": 0x33, "Period": 0x34, "Slash": 0x35,
    **{f"NumPad{number}": code for number, code in enumerate(
        (0x52, 0x4F, 0x50, 0x51, 0x4B, 0x4C, 0x4D, 0x47, 0x48, 0x49))},
    "Decimal": 0x53, "Add": 0x4E, "Subtract": 0x4A, "Multiply": 0x37, "Divide": 0xB5,
}
ACTIONS = {     # name: label, the game's number for it, the game's own keys
    "left": ("Move left", 1, ("Left",)),
    "right": ("Move right", 2, ("Right",)),
    "soft_drop": ("Soft drop", 4, ("Down",)),
    "hard_drop": ("Hard drop", 5, ("Space",)),
    "rotate_cw": ("Rotate clockwise", 7, ("Up", "X", "End", "PageUp")),
    "rotate_ccw": ("Rotate counterclockwise", 8,
                   ("Z", "LControl", "RControl", "Home", "PageDown")),
    "hold": ("Hold", 6, ("LShift", "RShift", "C", "Insert")),
    **{f"item_target_{number}": (f"Item target {number}", 8 + number, (str(number), key))
       for number, key in enumerate("QWEASD", 1)},
    "use_item": ("Use item", 15, ("Grave", "V")),
    "discard_item": ("Discard item", 16, ("T", "R")),
}
SPEEDS = {      # name: label, the most, the game's own; in ms
    "das_ms": ("DAS", 1000, 145), "arr_ms": ("ARR", 500, 33), "soft_drop_arr_ms": ("SDF", 500, 33)}
DEFAULT_CONTROLS = {
    "enabled": True, **{name: own for name, (_, _, own) in SPEEDS.items()},
    "keys": {"left": ["Left"], "right": ["Right"], "soft_drop": ["Down"], "hard_drop": ["Space"],
             "rotate_cw": ["Up", "X"], "rotate_ccw": ["Z", "LControl", "RControl"],
             "hold": ["LShift", "RShift", "C"]}}


def check_controls(controls: dict) -> dict:
    """The settings in the format of h-tetra's controls.json, if nothing is wrong with them."""
    controls = {**DEFAULT_CONTROLS, **controls}
    checked = {"enabled": bool(controls["enabled"]), "keys": {}}
    for name, (label, most, _) in SPEEDS.items():
        value = str(controls[name]).strip()
        if not value.isdecimal() or int(value) > most:
            raise LaunchError(f"{label} must be a whole number from 0 to {most}.")
        checked[name] = int(value)
    used = [key for keys in controls["keys"].values() for key in keys]
    if not KEYS.keys() >= set(used) or len(used) > len(set(used)):
        raise LaunchError("A key is set for two actions, or cannot be used.")
    for action, (label, _, _) in ACTIONS.items():
        if keys := controls["keys"].get(action):
            checked["keys"][action] = list(keys)
        elif action in DEFAULT_CONTROLS["keys"]:
            raise LaunchError(f"Set a key for: {label}.")
    return checked


def load_controls(game: Path) -> dict:
    """The saved settings; before there are any, those of h-tetra in the game's folder."""
    for folder in FOLDER, game:
        try:
            return check_controls(json.loads((folder / "controls.json").read_text("utf-8")))
        except (OSError, ValueError, TypeError, AttributeError, LaunchError):
            pass
    return DEFAULT_CONTROLS


def write_controls(game: Path, controls: dict) -> None:
    file = game / "controls.runtime.bin"
    if not controls["enabled"]:
        file.unlink(missing_ok=True)
        return
    table = bytearray(b"\xFF" * 256)
    for action in controls["keys"]:
        for key in ACTIONS[action][2]:
            table[KEYS[key]] = 0
    for action, keys in controls["keys"].items():
        for key in keys:
            table[KEYS[key]] = ACTIONS[action][1]
    file.write_bytes(struct.pack("<4s3I256sI", b"HTC2", 1, controls["das_ms"], controls["arr_ms"],
                                 bytes(table), controls["soft_drop_arr_ms"]))


# ---- The account --------------------------------------------------------------------------

def request_ticket(server: str, secure: bool, **request) -> str:
    """Log in or register at the server's account service (tet4server/accounts.py)."""
    try:
        connection = socket.create_connection((server, ACCOUNTS_PORT), timeout=15)
        if secure:
            context = ssl.create_default_context()
            connection = context.wrap_socket(connection, server_hostname=server)
        with connection, connection.makefile("rb") as replies:
            connection.sendall(json.dumps(request).encode() + b"\n")
            reply = json.loads(replies.readline())
    except (OSError, ValueError) as error:
        raise LaunchError(f"Could not reach the server {server}: check the address, or try again "
                          f"later.\n({error})") from None
    if reply["ok"]:
        if request.get("launcher") and reply.get("launcher") != request["launcher"]:
            raise LaunchError("This server has not enabled shared pieces. Turn off Shared pieces to join.")
        return reply["ticket"]
    if request.get("launcher") and reply["error"] == "bad request":
        raise LaunchError("This server has not enabled shared pieces. Turn off Shared pieces to join.")
    kind = WrongPassword if reply["error"] == "wrong name or password" else LaunchError
    raise kind(f"The server says: {reply['error']}.")


def saved_password(server: str, name: str) -> str:
    try:
        return keyring.get_password("Tet4Launcher", f"{server}:{name}".casefold()) or ""
    except Exception:           # there is no keyring, or it is locked
        return ""


def save_password(server: str, name: str, password: str) -> bool:
    try:
        keyring.set_password("Tet4Launcher", f"{server}:{name}".casefold(), password)
        return True
    except Exception:
        return False


# ---- The start ----------------------------------------------------------------------------

def load_settings() -> dict[str, str]:
    settings = {"server": DEFAULT_SERVER, "game": "", "name": "", "shared_pieces": "0"}
    try:
        saved = json.loads((FOLDER / "launcher.json").read_text("utf-8"))
        return {key: str(saved.get(key, value)) for key, value in settings.items()}
    except (OSError, ValueError, AttributeError):
        return settings


def save(file: str, settings: dict) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    (FOLDER / file).write_text(json.dumps(settings, indent=2), "utf-8")


def play(settings: dict, password: str, secure: bool, gender: str = "", report=print,
         started=lambda: None) -> None:
    """Log in, or with a gender create the account, and start the game. Returns when it ends."""
    from friends import attend

    def start(addresses: str) -> subprocess.Popen:
        process = start_game(game, start_string(server, name, ticket, addresses), executable)
        report("The game is starting. Have fun!")
        started()
        return process

    game, server, name = check_game(settings["game"]), settings["server"], settings["name"]
    save("launcher.json", settings)
    try:
        write_controls(game, load_controls(game))
    except OSError as error:
        raise LaunchError("Your keys cannot be written into the game's folder. Move it to a place "
                          f"where you may write, such as your documents.\n({error})") from None
    report("Creating the account..." if gender else "Logging in...")
    request = dict(op="register", gender=gender) if gender else dict(op="login")
    image = None
    if settings.get("shared_pieces") == "1":
        from shared_bag import launch_image
        image = launch_image(game)
        request["launcher"] = "tet4-bag-v1"
    ticket = request_ticket(server, secure, name=name, password=password, **request)
    saved = save_password(server, name, password)
    report("Starting the game..." + ("" if saved else " (No keyring: the password is not saved.)"))
    executable = None
    try:
        if image is not None:
            with NamedTemporaryFile(dir=game, prefix="Tet4-shared-", suffix=".exe", delete=False) as copy:
                executable = Path(copy.name)
                copy.write(image)
        asyncio.run(attend(game, start, server, secure, name, ticket))
    finally:
        if executable is not None:
            with suppress(FileNotFoundError, PermissionError):
                executable.unlink()


def console(settings: dict, given: dict, secure: bool) -> None:
    """Everything asked in the terminal, but what the command line gives."""
    def ask(question: str, default: str) -> str:
        return input(f"{question} [{default}]: ").strip() or default

    for key, question in (("server", "Server"), ("game", "Game folder"), ("name", "Account name")):
        settings[key] = given[key] or ask(question, settings[key])
    saved = saved_password(settings["server"], settings["name"])
    password = getpass.getpass("Password [saved]: " if saved else "Password: ") or saved
    try:
        play(settings, password, secure)
    except WrongPassword as error:
        if ask(f"{error} Create this account? y/n", "n") != "y":
            raise
        if getpass.getpass("Password again: ") != password:
            raise LaunchError("The passwords are not the same.") from None
        play(settings, password, secure, ask("Gender, M or F", "M").upper())


# ---- The window ---------------------------------------------------------------------------

def window(settings: dict, secure: bool) -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    root = tk.Tk()
    root.title("Tet4 Launcher")
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=16)
    frame.grid()
    fields = {key: tk.StringVar(value=value) for key, value in settings.items()}
    fields["password"] = tk.StringVar(value=saved_password(settings["server"], settings["name"]))
    status = tk.StringVar(value="Choose your game folder, then log in or create an account.")
    calls = queue.SimpleQueue()

    def tell(*call) -> None:
        """What a thread uses, as it may not touch the window: the function and its arguments."""
        calls.put(call)

    def listen() -> None:
        while not calls.empty():
            function, *arguments = calls.get()
            function(*arguments)
        root.after(100, listen)

    def browse() -> None:
        if folder := filedialog.askdirectory(title="The folder that contains Tet4.exe"):
            fields["game"].set(str(Path(folder)))

    for row, (key, label) in enumerate((("server", "Server"), ("game", "Game folder"),
                                        ("name", "Account name"), ("password", "Password"))):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
        entry = ttk.Entry(frame, textvariable=fields[key], width=42,
                          show="•" if key == "password" else "")
        entry.grid(row=row, column=1, pady=3)
        if key in ("server", "name"):       # the password is that of another account then
            fields[key].trace_add("write", lambda *_: fields["password"].set(""))
        if key == ("password" if settings["name"] else "name"):
            entry.focus()
    ttk.Button(frame, text="Browse...", command=browse).grid(row=1, column=2, padx=(6, 0))
    ttk.Checkbutton(frame, text="Shared pieces (compatible online rooms)",
                    variable=fields["shared_pieces"], onvalue="1", offvalue="0").grid(
                        row=4, column=0, columnspan=3, sticky="w")
    buttons = ttk.Frame(frame)
    buttons.grid(row=5, column=0, columnspan=3, pady=(12, 6))
    ttk.Label(frame, textvariable=status, wraplength=420).grid(row=6, column=0, columnspan=3,
                                                               sticky="w")

    def enable(yes: bool) -> None:
        for button in buttons.winfo_children():
            button.state(["!disabled" if yes else "disabled"])
        root.bind("<Return>", lambda _: start() if yes else None)

    def start(gender: str = "") -> None:
        if not fields["game"].get():
            browse()
        chosen = {key: variable.get().strip() for key, variable in fields.items()
                  if key != "password"}
        password = fields["password"].get()
        if not chosen["name"] or not password:
            status.set("Enter your account name and password.")
        elif chosen["game"]:
            enable(False)
            threading.Thread(target=work, args=(chosen, password, gender), daemon=True).start()

    def work(chosen: dict, password: str, gender: str) -> None:
        """In a thread."""
        try:
            play(chosen, password, secure, gender, lambda text: tell(status.set, text),
                 lambda: tell(root.after, 3000, root.withdraw))
        except WrongPassword:
            tell(offer_account, chosen["name"], password)
        except (LaunchError, OSError) as error:
            tell(fail, str(error))
        else:
            tell(root.destroy)

    def translate() -> None:
        if not fields["game"].get():
            browse()
        if game := fields["game"].get():
            enable(False)
            status.set("Making an English copy of the game. This takes a minute...")
            threading.Thread(target=make_english, args=(game,), daemon=True).start()

    def make_english(game: str) -> None:
        """In a thread."""
        try:
            from english import make_copy
            tell(fields["game"].set, str(make_copy(Path(game))))
        except Exception as error:          # no Pillow, no room, files that are not the game's
            tell(fail, f"Could not make the English copy. {error}")
        else:
            tell(status.set, "The English copy is ready. Click Play.")
            tell(enable, True)

    def fail(error: str) -> None:
        status.set("Try again.")
        messagebox.showerror("Tet4 Launcher", error, parent=root)
        enable(True)

    def offer_account(name: str, password: str) -> None:
        enable(True)
        status.set("Wrong name or password.")
        account = NewAccount(root, "Create an account?").result
        if account:
            again, gender = account
            if again == password:
                start(gender)
            else:
                status.set("The passwords are not the same. Try again.")

    class NewAccount(simpledialog.Dialog):
        def body(self, frame):
            ttk.Label(frame, wraplength=340, text=(
                "Wrong name or password. If you have no account yet, type the password again to "
                "create one with this name.")).grid(columnspan=2, sticky="w", pady=(0, 8))
            self.again, self.gender = tk.StringVar(), tk.StringVar(value="M")
            entry = ttk.Entry(frame, textvariable=self.again, show="•", width=42)
            entry.grid(columnspan=2, sticky="w")
            ttk.Label(frame, text="Play as (the shop has emblems only for one or the other):").grid(
                columnspan=2, sticky="w", pady=(8, 0))
            for column, (value, label) in enumerate((("M", "a man"), ("F", "a woman"))):
                ttk.Radiobutton(frame, text=label, value=value, variable=self.gender).grid(
                    row=3, column=column, sticky="w")
            return entry

        def apply(self) -> None:
            self.result = self.again.get(), self.gender.get()

    ttk.Button(buttons, text="Play", command=start).grid(row=0, column=0, padx=4)
    ttk.Button(buttons, text="Keys and speed...", command=lambda: controls_window(
        root, load_controls(Path(fields["game"].get())))).grid(row=0, column=1, padx=4)
    ttk.Button(buttons, text="Make it English", command=translate).grid(row=0, column=2, padx=4)
    enable(True)
    listen()
    root.mainloop()


TK_KEYS = {     # Tk's names for keys, where they differ
    "space": "Space", "Shift_L": "LShift", "Shift_R": "RShift", "Control_L": "LControl",
    "Control_R": "RControl", "Prior": "PageUp", "Next": "PageDown", "Caps_Lock": "CapsLock",
    "BackSpace": "Backspace", "grave": "Grave", "minus": "Minus", "equal": "Equals",
    "bracketleft": "LeftBracket", "bracketright": "RightBracket", "backslash": "Backslash",
    "semicolon": "Semicolon", "apostrophe": "Quote", "comma": "Comma", "period": "Period",
    "slash": "Slash", "KP_Decimal": "Decimal", "KP_Delete": "Decimal", "KP_Add": "Add",
    "KP_Subtract": "Subtract", "KP_Multiply": "Multiply", "KP_Divide": "Divide",
    **{f"KP_{number}": f"NumPad{number}" for number in range(10)},
    **{f"KP_{name}": f"NumPad{number}" for number, name in enumerate(
        ("Insert", "End", "Down", "Next", "Left", "Begin", "Right", "Home", "Up", "Prior"))},
}
WINDOWS_NUMPAD = {      # there Tk does not tell the number pad from other keys, but the code does
    **{0x60 + number: f"NumPad{number}" for number in range(10)},
    0x6A: "Multiply", 0x6B: "Add", 0x6D: "Subtract", 0x6E: "Decimal", 0x6F: "Divide"}


def key_name(keysym: str, keycode: int) -> str | None:
    """The name in KEYS of a key that Tk reports, None if the game cannot use it."""
    if WINDOWS and keycode in WINDOWS_NUMPAD:
        return WINDOWS_NUMPAD[keycode]
    name = TK_KEYS.get(keysym, keysym.upper() if len(keysym) == 1 else keysym)
    return name if name in KEYS else None


def controls_window(parent, controls: dict) -> None:
    """The keys and speed settings, as h-tetra's launcher has them."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    window = tk.Toplevel(parent)
    window.title("Keys and speed")
    window.resizable(False, False)
    window.transient(parent)
    frame = ttk.Frame(window, padding=14)
    frame.grid()
    speeds = {name: tk.StringVar() for name in SPEEDS}
    enabled = tk.BooleanVar(value=controls["enabled"])
    boxes = {(action, column): tk.StringVar() for action in ACTIONS for column in range(3)}
    waiting = None              # the box that the next key goes into

    def text(words: str, **grid) -> None:
        ttk.Label(frame, text=words, wraplength=540).grid(
            columnspan=4, sticky="w", **{"pady": 4, **grid})

    def show(keys: dict) -> None:
        nonlocal waiting
        waiting = None
        for (action, column), box in boxes.items():
            box.set((keys.get(action, []) + ["—"] * 3)[column])

    def shown() -> dict:
        return {action: [boxes[action, column].get() for column in range(3)
                         if boxes[action, column].get() in KEYS] for action in ACTIONS}

    def pick(box: tuple) -> None:
        nonlocal waiting
        show(shown())
        waiting = box
        boxes[box].set("press a key")
        window.focus_set()      # the key is for the window, not for the button

    def clear(box: tuple) -> None:
        boxes[box].set("—")
        show(shown())

    def press(event) -> str | None:
        key = key_name(event.keysym, event.keycode)
        if waiting and event.keysym == "Escape":
            clear(waiting)
            return "break"
        if waiting and key:
            for box in boxes.values():      # one key, one action
                if box.get() == key:
                    box.set("—")
            boxes[waiting].set(key)
            show(shown())
        return "break" if waiting or key else None

    def original_speed() -> None:
        for name, (_, _, own) in SPEEDS.items():
            speeds[name].set(str(own))

    def reset() -> None:
        show(DEFAULT_CONTROLS["keys"])
        original_speed()
        enabled.set(True)

    def keep() -> None:
        try:
            save("controls.json", check_controls({
                "enabled": enabled.get(), "keys": shown(),
                **{name: speed.get() for name, speed in speeds.items()}}))
        except (LaunchError, OSError) as error:
            messagebox.showerror("Keys and speed", str(error), parent=window)
        else:
            window.destroy()

    text("Click a box and press a key, or Esc to leave the box empty.")
    for row, (action, (label, _, _)) in enumerate(ACTIONS.items(), 1):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10))
        for column in range(3):
            button = ttk.Button(frame, textvariable=boxes[action, column], width=14,
                                takefocus=False, command=lambda box=(action, column): pick(box))
            button.grid(row=row, column=column + 1, padx=2, pady=1)
            button.bind("<Button-3>", lambda _, box=(action, column): clear(box))
    text("Item rows left empty keep the game's own item keys (1-6 and Q W E A S D, ` or V to use, "
         "T or R to discard), except keys used above.")
    line = ttk.Frame(frame)
    line.grid(columnspan=4, sticky="w")
    for name, (label, most, _) in SPEEDS.items():
        speeds[name].set(str(controls[name]))
        ttk.Label(line, text=f"{label} (ms)").pack(side="left", padx=(0, 4))
        ttk.Spinbox(line, from_=0, to=most, width=6, textvariable=speeds[name]).pack(
            side="left", padx=(0, 14))
    text("DAS: the wait before a held key repeats. ARR: the time between repeated moves (0: "
         "straight to the wall). SDF: the time between soft drop steps (0: straight down; the "
         "lock delay stays the same).")
    ttk.Checkbutton(frame, text="Use these keys and speeds (off: the game's own)",
                    variable=enabled).grid(columnspan=4, sticky="w")
    text("Changes apply from the next game start.")
    line = ttk.Frame(frame)
    line.grid(columnspan=4)
    for label, command in (("Reset to defaults", reset), ("Original speed", original_speed),
                           ("Save", keep), ("Cancel", window.destroy)):
        ttk.Button(line, text=label, command=command).pack(side="left", padx=4)
    show(controls["keys"])
    window.bind("<KeyPress>", press)
    window.grab_set()
    window.focus_set()


def main() -> int:
    parser = argparse.ArgumentParser(description="Logs in to a Tet4 server and starts your copy of "
                                     "the original game.")
    parser.add_argument("--console", action="store_true", help="ask in the terminal, no window")
    parser.add_argument("--insecure", action="store_true",
                        help="do without TLS, for a server that has no certificate")
    parser.add_argument("--server", help="its address")
    parser.add_argument("--game", metavar="FOLDER", help="the original game")
    parser.add_argument("--name", help="your account")
    parser.add_argument("--shared-pieces", action=argparse.BooleanOptionalAction,
                        help="join compatible rooms using the common piece queue")
    options = parser.parse_args()
    given = {key: getattr(options, key) for key in ("server", "game", "name")}
    settings = load_settings()
    if options.shared_pieces is not None:
        settings["shared_pieces"] = str(int(options.shared_pieces))
    if not options.console:
        window({key: given.get(key) or value for key, value in settings.items()}, not options.insecure)
        return 0
    try:
        console(settings, given, not options.insecure)
        return 0
    except (LaunchError, OSError) as error:
        print(error, file=sys.stderr)
    except (EOFError, KeyboardInterrupt):
        print()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
