# tet4-server

Play Hangame's Tetris of 2012 (`Tet4.exe` 1.3.4) online again. Here are a server for the original game
and a launcher that connects your copy of the game to it. The game itself is **not included**: you need
its folder, the one with `Tet4.exe`.

## Play on Windows

1. Download **Tet4Launcher.exe** from the
   [latest release](https://github.com/pie27182/tet4-server/releases/latest) and run it. Windows may
   warn of an unknown publisher: click **More info**, then **Run anyway**.
2. Click **Browse...** and choose the folder of your game.
3. Enter an account name and a password and click **Play**. If the account does not exist yet, the
   launcher offers to create it.

**Keys and speed...** sets your keys, up to three for an action, and how fast a held key moves the
piece: DAS, ARR and SDF, as in h-tetra's launcher.

**Make it English** copies your game into a folder beside it, `…-english`, translates the copy, its
pictures too, and chooses it. The original stays as it is, and players of both meet in the same rooms.

The launcher stays in the background until you leave the game, and brings your friends and whispers into
it. In the game's folder it writes only `controls.runtime.bin`, your keys, and while you play three files,
`social.*.bin` and `tet4server….cfg`. It remembers the password in the password store of your system.

## Play on Linux

You need Wine and Python 3.10 or newer with Tk:

```bash
sudo apt install wine git python3 python3-tk
```

```bash
git clone https://github.com/pie27182/tet4-server.git
```

```bash
python3 tet4-server/tools/client.py
```

The same window opens; `--console` asks in the terminal instead. To remember the password it needs
`python3-keyring` (on Arch Linux `python-keyring`) and a password store such as GNOME Keyring; without
them it asks every time. **Make it English** needs Pillow 10.1 or newer, `python3-pil` (`python-pillow`);
`python3 tet4-server/tools/english.py GAME_FOLDER` does the same without the window.

For the same piece sequence as the web client and bot, turn on **Shared pieces** in the
launcher or pass `--shared-pieces` in console mode. Use the original Tet4 1.3.4 folder.
The launcher runs a temporary copy and leaves `Tet4.exe` untouched. Each player must
support shared pieces, and the room must be **No Map** in Item or No Item mode. Other
rounds use the original local generator. The server and launcher both need this update.
The separately translated executable runs with this option off.

## If something goes wrong

| | |
|---|---|
| "Could not reach the server" | It may be offline. Check the address and try again later. |
| "Wrong name or password" | Names are in lower case. "Name taken" means that somebody has it already. |
| "… is not the one of Hangame Tetris 1.3.4" | Choose the folder of the original game, not of another version. |
| Broken letters in the game | **Make it English**. Or for the Korean game: Windows settings, Time & language, Language & region, Administrative language settings, set the language for non-Unicode programs to Korean and restart. |
| No friends' requests, no whispers | The launcher has to stay open: it hides its window, but do not end it. If you closed a request with the cross, let your friend ask again, or add them yourself. |
| The game closes at once | See `game.log` in `%LOCALAPPDATA%\Tet4`, on Linux in `~/.local/share/tet4`. |

Use a password that you use nowhere else.

## What works

- The lobby: players, chat, rooms, quick join, profiles (including a school's name and rank),
  invitations, several channels, reports.
- Friends: click a name in the list of players to add one, and you see where your friends are and can
  join them. `/w name text` whispers to any player.
- Guilds: the flag beside your name opens a page to enter one. From the next start on its members have a
  tab with each other, and a chat.
- Rooms of two to six, alone or in teams: items, no items, race, survival and painting; maps, passwords,
  the watch mode, sending a player away.
- Single Mode with your records and your rank among all players.
- 내공 and the 26 grades, wins, streaks and speeds; TP, the shop with everything in it for TP, gifts,
  missions and Happy Cubes.

What the original had and this server has not: arenas by grade, coupons and real money. More is in
[`docs/PROTOCOL.md`](docs/PROTOCOL.md#14-what-this-server-leaves-out).

## Run a server

It needs Python 3.10 or newer and nothing else.

```bash
python3 -m tet4server --db tet4.db
```

```bash
python3 tools/client.py --server 127.0.0.1 --insecure
```

To play in a browser, get the
[browser client](https://github.com/pie27182/tet4-online-web-client), convert the game's files as its
README says, and give the server its built `dist`. Then open `http://localhost:8080`:

```bash
python3 -m tet4server --db tet4.db --web /path/to/tet4-online-web-client/dist
```

[`docs/DEPLOY.md`](docs/DEPLOY.md) puts it on the internet and covers operator grants.

## Read on

| | |
|---|---|
| [`docs/RULES.md`](docs/RULES.md) | the game's rules, and how we know them |
| [`docs/PROTOCOL.md`](docs/PROTOCOL.md) | how the game talks to a server: enough to write your own |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | how this one is built |
| [`docs/DEBUGGING.md`](docs/DEBUGGING.md) | how to look at the client |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | how to help |

## Releases

A tag such as `v1.2.0` makes [GitHub](.github/workflows/release.yml) test everything, build
`Tet4Launcher.exe` and publish it.
