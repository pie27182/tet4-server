"""Opt-in 1.3.4 adapter. Patch only a temporary launch copy, never the source EXE."""

import hashlib
import struct
from pathlib import Path

from client import ORIGINAL, LaunchError
from english import Program

RECV = 0x45871B                   # after StartOk.Deserialize, before interpreting map cells
RESET = 0x57D020                  # local matrix's bag reset
DRAW = 0x4E792B                   # rand call used for the bag index, not effects or music
INFO = 0x4FBB80
EMPTY_BAG = 0x4E7150
RAND = 0x4EE5B0


def u32(value: int) -> bytes:
    return struct.pack("<I", value)


def jump(source: int, target: int, opcode: bytes = b"\xe9") -> bytes:
    return opcode + struct.pack("<i", target - source - 5)


def patch(exe: bytes) -> bytes:
    if hashlib.sha256(exe).hexdigest() != ORIGINAL:
        raise LaunchError("Shared pieces require the original Tet4.exe 1.3.4 in this folder.")

    program = Program(exe)
    if len(exe) % 512 or program.table + (len(program.sections) + 2) * 40 > program.sections[0][3]:
        raise LaunchError("This executable has no room for the shared-piece adapter.")
    state = program.add(bytes(6))
    pending, active = state + 4, state + 5
    program = Program(program.finish(b".t4rng", 0xC0000040))   # writable RNG state, no code

    def install_call(at: int, original: int, code: bytes) -> None:
        offset = program.place(at)
        if program.data[offset:offset + 5] != jump(at, original, b"\xe8"):
            raise LaunchError("The shared-piece adapter could not verify a client instruction.")
        address = program.base + program.size + len(program.added)
        program.add(code + jump(address + len(code), original))
        program.data[offset:offset + 5] = jump(at, address, b"\xe8")

    # Read the deserialized byte vector at esp+50h/54h in the caller's frame.
    # The call adds a return address. Only the server's 8-byte T4Q! confirmation arms it.
    accept = (b"\x8b\x40\x04\xa3" + u32(state)    # mov eax,[eax+4]; mov [state],eax
              + b"\xfe\x05" + u32(pending))        # inc byte [pending]
    tagged = b"\x81\x38T4Q!\x75" + bytes([len(accept)]) + accept
    receive = (b"\xc6\x05" + u32(pending) + b"\x00" # mov byte [pending], 0
               b"\x8b\x44\x24\x54\x8b\x54\x24\x58" # mov eax,[esp+54h]; mov edx,[esp+58h]
               b"\x29\xc2\x83\xfa\x08\x75" + bytes([len(tagged)]) + tagged)
    install_call(RECV, INFO, receive)

    # Reset activates a confirmation exactly once. Practice and later legacy rounds
    # therefore use the original stream. Tail-call the original list clear.
    offset = program.place(RESET)
    clear = b"\xb9" + u32(0x64CE10)                # mov ecx, global piece bag
    if program.data[offset:offset + 10] != clear + jump(RESET + 5, EMPTY_BAG):
        raise LaunchError("The shared-piece adapter could not verify the bag reset.")
    reset = (b"\xa0" + u32(pending) + b"\xa2" + u32(active)
             + b"\xc6\x05" + u32(pending) + b"\x00" + clear)
    address = program.base + program.size + len(program.added)
    program.add(reset + jump(address + len(reset), EMPTY_BAG))
    program.data[offset:offset + 5] = jump(RESET, address)

    # Same MSVCR90 arithmetic as the legacy call, with a round-local state.
    step = (b"\x69\x05" + u32(state) + u32(214013)
            + b"\x05" + u32(2531011) + b"\xa3" + u32(state)
            + b"\xc1\xe8\x10\x25\xff\x7f\x00\x00\xc3")
    draw = b"\x80\x3d" + u32(active) + b"\x00\x74" + bytes([len(step)]) + step
    install_call(DRAW, RAND, draw)
    return program.finish(b".t4hook", 0x60000020)   # executable hooks, read-only


def launch_image(game: Path) -> bytes:
    return patch((game / "Tet4.exe").read_bytes())
