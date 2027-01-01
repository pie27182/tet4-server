# Studying the client

How to see what `Tet4.exe` does, for whoever wants to add something to the server or put it right.

## Run it against your own server

```bash
python3 -m tet4server --db test.db --log-level DEBUG
```

```bash
python3 tools/client.py --console --insecure --server 127.0.0.1 --game ~/Tet4 --name alice
```

Run the second line again, with another name, for each further player. The log has every message with
its fields, leaving out those that are zero or empty:

```
bob <- Channel_GameJoinRoomToS member='bob' room=1
bob -> Channel_GameJoinRoomToC game_id='TET4' sub_id='0015A' channel_id='TET40015A001' room=1 …
```

`unknown message` is one without an entry in [`messages.txt`](../tet4server/client/messages.txt).

**An empty file named `jingjing`** in the game's folder makes Hangame's framework name its errors: a
message box then says, for example, `Failed CMetpParserRet.GetString() key:k301e` instead of an unknown
error (0x6010C9E0 in `HgCom3.dll`).

Outside Windows the launcher keeps Wine's output in `~/.local/share/tet4/game.log`. To have more in it,
set `WINEDEBUG`, for example to `+timestamp,+seh,+winsock`.

## Read its code

- `Tet4.exe` was built with Visual C++ 2008 and MFC 9; `neon9.dll` draws its windows, which are
  described in `Tet4/xml/`. Hangame's framework is in the `Hg*.dll` beside it. These export their C++
  names with types; in `Tet4.exe` the class names are in the RTTI, where the messages are `Cmd_…`.
- Ghidra reads all of them. But by itself it misses an eighth of the code of `Tet4.exe`, the functions
  that are reached only through pointers, such as the handlers of windows and buttons: make a function
  at every address that a table of pointers names.
- Start at the address that `messages.txt` gives for a message. The tables of all receivers are filled
  in at 0x6014D120 (`HgCom3.dll`), 0x0045B410 and, for the shop, 0x005424A0 (`Tet4.exe`).
- A button of the lobby calls `Evt_…` in `HgCtr3.dll`, which calls `Msg_Send…` in `HgModel3.dll` by the
  names of an object and a function (`"channel"`, `"send…"`), and that sends the message. An answer is
  turned into a list of keys (`k3e`, `k42e` …) and goes to `Net_…` in `HgCtr3.dll`. Tetris's own
  messages, those of layer 3, are handled in `Tet4.exe` directly.
- `winedbg Tet4.exe "START STRING"` stops at these addresses: `break *0x00459B20` is the result board.

## Known trouble of the client itself

- It starts some seconds late if `tpacksvr.tp.casual.hangame.com` leads to a computer that does not
  answer ([PROTOCOL.md](PROTOCOL.md), section 1).
- When it loses the connection, it speaks of an unknown error (알수 없는 오류) and stays open without a
  server. It wants to renew a cookie of Hangame's site, which it never had: `k301e` of the start string.
- From the second room of a session on it may crash as it enters one: `C:\hangamelog.txt` then says
  0x0066E54F. This is the part of the fans' build that shows the fields of others. Thirty times a
  second it reads the player's place in the room before, by a pointer (0x0064EBDC) that is set when a
  room is made (0x0057AA29) and never cleared. If the new room has another kind of field (a race,
  survival, painting or the others) the room before is freed, and the client then loads the new one for
  0.7 seconds, in which that code does not run. Only after this does it ask the server for the room, and
  from there until `Room_EnterRoomToC` the code runs on what is left in the freed memory: once on
  the same computer, more often the longer the way to the server is. Most of the time it finds nothing that
  it follows. The first time may come before any answer could. So the server can only keep the
  rest short: it answers the shares of a game socket at once, except for Single Mode.
- If a player who is out practises (혼자연습) when the game ends, the sign 연습중 stays in place of the
  mode's, in the next game too. Only the end of a practice takes it away (0x00583140).
