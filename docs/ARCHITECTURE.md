# Architecture

The server has two halves. [`rules/`](../tet4server/rules) is the game: players, rooms, matches,
ratings, the shop. It knows no message and no socket. [`client/`](../tet4server/client) is all that
`Tet4.exe` makes necessary: its bytes, its messages, and who hears what when. What the rules are is in
[`RULES.md`](RULES.md), what the client expects in [`PROTOCOL.md`](PROTOCOL.md).

```
tet4server/
  server.py         options, processes, sockets
  settings.py       every number that this server decides for itself
  accounts.py       the account service, for the launcher
  web.py            the door for browsers: the files of the browser client, and WebSockets
  friends.py        friends, whispers, guilds and watched fields, also for the launcher
  database.py       one SQLite file: a row for each player, who is where, who are friends,
                    which games have watchers
  upgrade.py        takes over the database of version 0.1.6 or older
  rules/
    lobby.py        Player, Room, Lobby
    match.py        one multiplayer game: who is out, the places, what it brings
    rating.py       내공 and grades
    profile.py      what is kept of a player
    missions.py     missions
    goods.py        the shop's products, from goods.txt
  client/
    codec.py        messages as bytes and back, from messages.txt
    cipher.py       the encryption
    connection.py   one encrypted socket; sending to many
    front.py        the directory of channels
    channel.py      the channel socket: login, lobby, profiles, shop
    game.py         the game socket: a room and its games
    players.py      Tet4.exe's Player and Lobby: the sockets to reach them by
    views.py        what the players see of the server's state, as messages
tools/
  client.py         the launcher
  friends.py        and its part in friends and whispers; mailbox.asm is a small program for Wine
  watch.py          the fields that a player sees who sits a game out
  pages.py          the web pages that the game opens: a guild's, and the refill of the shop
  english.py        makes an English copy of the game, with the texts in english/
  captions.py       and its pictures
  loadtest.py       many players at once
```

## From a message to its answer

```
Connection.receive      decrypts a frame and takes the message out of its batch
Handlers.handle         finds the function marked @on("Name") and calls it with (player, request)
the function            changes the lobby, the room or the profile, and sends
views, pack             the answer: fields by name, those left out are zero
Connection.send         to one client; lobby.tell and tell_room send to many
```

A profile is changed only inside `with lobby.changing(account) as [profile]:`, a transaction in the
database. If the block fails nothing of it is kept.

```python
@on("Channel_OrderTypeChangeDisplayMemberInfoToS")
def wear(player: Client, request) -> None:
    with player.lobby.changing(player.account) as [profile]:
        profile.wear(request.emblem, request.title)
    player.lobby.tell(views.new_decorations(player))
```

## Processes

A channel is a process with one event loop and nothing shared but the database. The first one also
has the directory, the account service and, on the same port, a line to every launcher: there it looks
in the database where the friends are, whichever channel that is. Handlers never wait, so none sees another's work half
done. Only the hashing of passwords, slow on purpose, runs in threads.

Every five seconds a channel calls the roll: players who have logged in to another channel are sent
away, those whose client has not said a word for a minute have gone, and the rest hear what is new, such
as a notice of the operators.

The cost of the server is the cipher: every byte is encrypted for every receiver. `encrypt_all` does
that for many at once in one big number, nearly five times as fast for a room of six. On four cores,
shared with the test's own players:

| Players | Channels | Moves delivered a second | Half within | 99% within | Each channel's CPU |
|---|---|---|---|---|---|
| 300 | 1 | 3,600 | 1.6 ms | 4 ms | 29% of a core |
| 1,200 | 4 | 7,300 | 2 ms | 17 ms | 17% of a core |

## The English copy

The server and the client always speak Korean with each other. [`english.py`](../tools/english.py)
changes only what a copy of the client shows, so both kinds of players meet in the same rooms. None of
the game's files is in this repository, only our texts and the places they belong to:

| In [`tools/english/`](../tools/english) | |
|---|---|
| `windows.txt`, `shop.txt` | the texts in the XML files: the windows, by name, and the products |
| `program.txt` | the texts inside `Tet4.exe` and its libraries, by address. One that is too long for its old place goes into a new section, `.english`, and whatever pointed to it is changed |
| `arriving.txt` | the texts that come from the server and the names of the maps, each beside the short Korean text it replaces. The client looks them up when it draws, with `look_up.asm` |
| `pictures.txt` | the captions in nearly 500 pictures, painted over by [`captions.py`](../tools/captions.py) |
| `line_break.asm` | long texts break between words. The client broke them anywhere, as Korean allows |

## To change something

- **A number**: `settings.py`. **A product or its price**: `goods.txt`. **A mission**: `missions.py`.
- **An English text of the game**: its list in `tools/english/`, which explains itself.
- **Another message**: its layout into `messages.txt`, then a function marked `@on("…")`, or a `pack`
  where the server has something to say.
- **Another client**: if it speaks the protocol of `Tet4.exe`, nothing changes here. If it has one of its
  own, it gets a package in place of `client/`, with a function `serve(lobby, reader, writer)` for each
  of its sockets and a `Lobby` that tells its players the news. `server.py` names these in one place,
  `listening`; the rules, the accounts and the database stay as they are.

## Tests

`python3 -m unittest discover -s tests -t .` takes ten seconds. The players in `tests/support.py` speak
the client's side of the protocol over real sockets; `test_cipher.py` and `test_codec.py` go by bytes
recorded from the real one.
