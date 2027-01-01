# Protocol

How `Tet4.exe` 1.3.4, Hangame's Tetris of 2012 in the build that its fans still play, talks to
a server. With this page, [the rules of the game](RULES.md) and three tables you can write a
server without looking at this one:

- [`messages.txt`](../tet4server/client/messages.txt): every message, its fields in the order of
  the wire, and what the client does with them. The server itself reads it.
- [`maps.txt`](../tet4server/client/maps.txt): the names of the client's maps.
- [`goods.txt`](../tet4server/rules/goods.txt): what the shop sells.

All of it was read in the decompiled client and seen to work in the running one; what was only read
is marked *(code)*. Numbers like 0x60903110 are the evidence, addresses in the client:
0x004… to 0x006… in `Tet4.exe`, 0x601… in `HgCom3.dll`, 0x602… in `HgCtr3.dll`, 0x606… in
`HgSock3.dll`, 0x609… in `HgModel3.dll`.

1. [Starting the client](#1-starting-the-client)
2. [Bytes](#2-bytes)
3. [The directory of channels](#3-the-directory-of-channels)
4. [The secure sockets](#4-the-secure-sockets)
5. [Batches](#5-batches)
6. [Entering a channel](#6-entering-a-channel)
7. [The lobby](#7-the-lobby)
8. [Rooms](#8-rooms)
9. [Games](#9-games)
10. [Single Mode](#10-single-mode)
11. [Profiles and the shop](#11-profiles-and-the-shop)
12. [Friends, whispers and guilds](#12-friends-whispers-and-guilds)
13. [What the client does alone](#13-what-the-client-does-alone)
14. [What this server leaves out](#14-what-this-server-leaves-out)

## 1. Starting the client

`Tet4.exe` takes one argument, which names the server and the player:

```
metp://SERVER:15000//go/go;k22e:4=TET4&k140e:5=0015A&k60e:6=Tetris&k3e:5=alice&k300e:32=TICKET&k10e:2=31&k11e:1=M&k31e:1=0&k87e:3=hgc&k126e:15=tet4server40123&k111e:4=none&k37e:0=&p139:1=1
```

`SERVER:15000` is the directory of channels. The fields are `key:length=value`, joined by `&`.
Without any of the first ten the client does not get into the lobby.

| Field | |
|---|---|
| `k22e`, `k140e` | the game, and the arena to play in (section 3) |
| `k3e`, `k300e` | the account, and the ticket to log in with (section 6): there is no password |
| `k60e` | the title of the window |
| `k87e`, `k126e` | name the file with the addresses of web pages (section 12) |
| `k10e`, `k11e`, `k31e` | have to be there; what the client shows comes from the server |
| `k111e`, `k37e` | have to be there for web pages to open: a password and a date for Hangame's log-in |
| `p139` | 1 lets another copy run beside this one |

The ticket comes from the server's own account service, which only the launcher uses: port 10455,
TLS, a line of JSON each way. (With `"op": "friends"` the connection stays open: section 12.)

```
{"op": "register", "name": "alice", "password": "…", "gender": "F"}
{"op": "login", "name": "alice", "password": "…"}
{"ok": true, "ticket": "…"}   or   {"ok": false, "error": "…"}
```

The client then has up to three connections: to the directory, to the **channel socket** of the
channel that it picks there, and, while the player is in a room, to that channel's **game socket**.

It looks for two more of Hangame's servers and does without them: `tpacksvr.tp.casual.hangame.com`,
port 10454, as the lobby opens (0x004ABE20; if that name leads to a computer that does not answer,
the client waits some seconds), and the messenger's, `gms.hangame.com`, port 10101 (0x004D4D90).

**Keys and speed.** The fans' build reads `controls.runtime.bin` in its folder as it starts
(0x006591E0): 276 bytes, little-endian. `"HTC2"`, u32 1, u32 DAS (ms, up to 1000), u32 ARR (up to
500), a byte with an action for each of the 256 DirectInput scan codes, u32 SDF (up to 500).
Actions: 0 none, 1 left, 2 right, 4 soft drop, 5 hard drop, 6 hold, 7 clockwise, 8 counterclockwise,
9 to 14 item at target 1 to 6, 15 use item, 16 discard item, 17 order of items, 21 help. 0xFF leaves
a key as the game has it.

## 2. Bytes

Numbers are big-endian: `u8 u16 u32 u64 i32 i64 f32`. `str` is a u32 count of bytes and the text in
CP949, `[x]` a u32 count and the elements.

On every socket a frame is a u32 length and as many bytes. A message is its u32 ID and its fields,
with nothing in between; a structure inside a message is just its fields. The client leaves out the
last fields of some messages: read them as zero or empty.

Messages have the names of the client's own classes. `…ToS` goes to the server, `…ToC` to the
client. Those of a running game have neither: they go from one client, through the server, to
everyone in the room.

## 3. The directory of channels

Plain frames, one message in each. `CDS_ReqSelect` is answered by `CDS_AnsSelect` with the same
`transaction`, `error` 0, and a row for each channel:

| GameID | SubID | ChannelID | ChannelIP | ChannelPort | ChannelName | MaxMember | MaxRoom | MemberCnt |
|---|---|---|---|---|---|---|---|---|
| TET4 | 0015A | TET40015A001 | 203.0.113.5 | 15001 | 자유서버1 | 2000 | 100 | 42 |

The client goes by the order of the columns, not by their names (0x60903600).

`SubID` is the arena. The client enters only a channel of the arena that it was started with. Use
`0015A`, the only one in the client's own list; in the practice arena, `01D0A`, for one, there are
no Happy Cubes.

With several channels the client picks one itself (0x60903110): of the three fullest between 10%
and 75%, by chance, the more free places the likelier; if there are none, of the three fullest below
10% *(code)*. In the lobby the player can change it (경기장 변경).

## 4. The secure sockets

The channel socket and the game socket encrypt every byte after an exchange of keys.

**Shares.** The client sends 48 bytes, then the server does. Read each as twelve little-endian u32
and decrypt it, two by two, with TEA and the key `21F72C9D CAE2A54B DE8F1DCA 97D23A1C`, which every
client has. XORed with each other they are twelve numbers, *m* (0x606042C0). The server's share may
be any 48 random bytes.

TEA is the ordinary one: 32 rounds, `sum` grows by 0x9E3779B9 before each, all modulo 2³².

```
a += ((b << 4) + key[0]) ^ ((b >> 5) + key[1]) ^ (sum + b)
b += ((a << 4) + key[2]) ^ ((a >> 5) + key[3]) ^ (sum + a)
```

**Streams.** Each direction has a state of two words and an MT19937, seeded by the `init_by_array`
of the reference code:

| | state | seed |
|---|---|---|
| client to server | *m*[6], *m*[7] | *m*[8] to *m*[11] |
| server to client | *m*[0], *m*[1] | *m*[2] to *m*[5] |

They go by blocks of two little-endian words. A block that a frame leaves unfinished goes on in the
next frame. (0x606057A0, 0x60605900)

```
cipher = plain ^ state ^ the generator's next two numbers
state  = TEA(state), with the key plain[0], plain[1], plain[0], plain[1]
```

Whoever records a connection can compute *m*: on the network the ticket is no secret.

**On the game socket, send the share 0.2 seconds late.** For Single Mode the client opens this
socket twice in a row. If the first connection has its share before the client gives it up, the
client says its first words on the second one before the exchange, in the clear, and enters the room
twice. Such a frame has `XLBP` in its bytes 4 to 7: skip it.

## 5. Batches

Inside the encryption a frame is the four letters `XLBP` and a batch: up to four messages with the
same ID, each in the slot of its layer. Layer 0 has the messages of Hangame's framework, 1 those of
its Korean services, 3 those of Tetris; 2 is not used. An empty slot before a filled one holds the
ID of `LayerAlignment`; empty slots at the end are left out. (0x601204A0, 0x601206E0)

```
XLBP  060BC39A Channel_GetMemberInfoToC  09D0057A  09D0057A  060BC39A Channel_OrderTypeGetMemberInfoTetrisToC
```

So a message is known by its ID *and* its layer. Some of Tetris's only exist as the companion of a
message of the framework with the same ID; below, "+" joins the two. Two messages of one layer need
two frames. The client reads a slot to the end of its layout and expects the next one right there,
so a layout has to be exact.

## 6. Entering a channel

What the client says is on the left, the answers are indented.

```
AuthToS                             the account and its ticket
    AuthToC                         login_result 0, or the client stops at a notice
Channel_GetUserIdByMemberIdToS      in the first channel only
    Channel_GetUserIdToC            the nickname
Channel_EnterChannelByUserIdToS
    Channel_EnterChannelToC         sub_id is the arena, room_size is 6
    Channel_GetMemberInfoToC + Channel_OrderTypeGetMemberInfoTetrisToC    the player's own record
    Channel_GaeaPrizeDataSvcKorToC              its Happy Cubes
    Channel_OrderTypeDayCntInfoTetrisToC        what it did today, and four of its items
Channel_GetMemberListToS
    Channel_GetMemberListToC + Channel_OrderTypeGetMemberListTetrisToC
Channel_GetRoomListToS
    Channel_GetRoomListToC          the rooms in use; the client fills up to 100 with free places
Item_GetItemStateToS
    Item_GetItemStateToC            empty; without it the client leaves again
    Shop_GetShopInfoToC             unasked, see below
Shop_GetInventoryInfoToS
    Shop_GetInventoryInfoToC
Channel_OrderTypeGetDisplayMemberInfoTetrisToS  of itself, kind 4
    Channel_OrderTypeGetDisplayMemberInfoTetrisToC
```

- **The first nickname.** `login_result` 20005 in `Channel_GetUserIdToC` opens a dialog. It asks by
  `Channel_CheckUserIdToS` whether a name is free and takes it by `Channel_MakeUserIdToS`; then the
  client goes on. From here on it calls itself by the nickname.
- **A full channel** is refused with `result` "v2e" and no reason: the client tries another one.
- **The shop's goods.** The client asks for them as the shop opens, but dialogs of the lobby sell
  some too, and close at once without them. So they are sent when the lobby opens.

## 7. The lobby

Everyone in the channel, in the lobby or in a room, is told what changes:

| | |
|---|---|
| a player comes (for the others) | `Channel_AddMemberToC` + `Channel_OrderTypeAddMemberTetrisToC` |
| a player goes | `Channel_DeleteMemberToC` |
| a room opens, or anything of it changes | `Channel_RoomInfoToC` |
| a room closes | the same, with nothing but its number |
| a player's record changes | `Channel_OrderTypeRefreshMemberToC` |
| a player shows another emblem or title | `Channel_OrderTypeChangeDisplayMemberInfoToC` |
| a player says something | `Chatting_HanChatStringToC` |

A client can also ask for a channel member's current record with
`Channel_OrderTypeRefreshMemberToS` (0x0042AD70). Its reply updates the named member in
the list (0x00446CE0) *(code)*.

And a player alone, of its own things:

| | |
|---|---|
| TP | `Shop_ChangePointInfoToC` |
| items, gifts, slots | `Shop_GetInventoryInfoToC` |
| the day's rooms and TP, and whether it has one of four items | `Channel_OrderTypeDayCntInfoTetrisToC` |
| Happy Cubes to open | `Channel_GaeaPrizeDataSvcKorToC` |

**Is it still there?** Left alone, a client says something every two minutes.
`Channel_DetectGhostToC` makes it answer at once, wherever the player is.

**Visiting** (게임 같이하기, a right click on a player). The client asks the directory again, then joins
the player's room like any other.

**Reports** (신고). `Channel_ComplaintSvcKorToS` from the lobby, `Room_ComplaintSvcKorToS` from a room.
The client thanks for one by itself.

**Notices.** `Notice_NoticeToC` runs `times` times through the field with the loudspeaker, above the list
of rooms. In a room it is a line of the chat.

**Sent away**, or not let in for a second login or a full channel: `Channel_BanishToC`, in place of
`Channel_EnterChannelToC`, which has no room for a reason. Leave the connection open. The client shows the reason, and ends at the click on OK. One in a room may only go back to the
lobby (0x0049A0F0), so the server says it three times. If the connection is just closed, the client
speaks of an unknown error, and stays open without a server.

## 8. Rooms

A room has a number, 1 to 100, and `options`, a text of seven letters explained in `messages.txt`.
Its state is 0 for no room, 4 open (waiting or playing with a free seat), 5 full.

```
Channel_AutoEnterRoomToS            the button; any number
Channel_CreateRoomToS               a click on a free place of the list; that number. The reply may as
                                    well lead into a room that somebody else has made there
    Channel_CreateRoomToC           the room, and the address of the game socket
Channel_GameJoinRoomToS             the list, quick join, a visit, an invitation
    Channel_GameJoinRoomToC         the same

then on the game socket, after the shares:
Room_EnterRoomToS                   the room and the nickname
    Room_EnterRoomToC
    Room_AddMemberToC               one for each member, itself included, and one to the others
```

A refusal has `result` "v2e" and a sentence in `error`; if that is empty, the client has one of its
own. The game socket brings no ticket: let in only a player who has just created or joined this room
on the channel socket, from the same address.

- **Leaving.** `Room_ExitRoomToS` → `Room_DeleteMemberToC` to everyone and to the one who leaves,
  whose client then closes the game socket. It names the host. A new host's client then sends the
  options that fit its own items.
- **During a game** without teams the exit button is dim until the player is out. In one with teams it
  books a leave after the game, and a second click takes that back; so does the window's cross in any
  game (0x004C0330, 0x00574700). Who goes at once has lost the connection.
- **The host changes the room.** `Room_AlterRoomToS` → `Room_GetRoomInfoToC` to the members.
- **The host picks a map.** `Room_OrderTypeMapSetTetrisToS` has the map's place in the client's list,
  `Room_OrderTypeMapSetTetrisToC` to the members has its name. This is what the table is for.
- **The host sends a member away.** `Room_ReqBanishMemberToS` → `Room_ReqBanishMemberToC` to that
  member, and then it has left. The vote before that is between the clients.
- **Invitations.** `Channel_InviteGameToMemberToS` → `Channel_InviteGameToMemberToC` to the player,
  whose `Channel_ResponseInviteGameToS` goes to the inviter as `…ToC`. Who accepts joins by itself, so
  the invitation has to bring the password. Both clients give up after 15 seconds.
- **Chat.** `Chatting_ChatStringToS` → `Chatting_ChatStringToC` to everyone in the room.

**The watch mode** (관전 모드) is the fans' work: a button with which a member sits the games out and
watches. All of it goes by `Room_OrderTypeSetSpeedLevelTetris`, whose kinds are in `messages.txt`.
Kind 0 is the original's speed level, for everyone. Kind 8, the button, is for the server alone: the
other clients would take it for a speed. It comes again every three seconds until acknowledged.
The big field that the watcher sees comes another way (section 12).

Once the host has pressed start, its client takes the game for started (the byte 0x28 of the room is 1)
and has no start button any more. When nobody is there to play against, the server answers with
`Room_OrderTypeRoomInfoTetris` to the host's own seat, whose 0 sets that back (0x00576C40), and kind 5, not in one batch.
Kind 5 alone shows the button only until the next player comes or goes.

## 9. Games

The clients play among themselves. What they say, the messages marked `relay`, the server passes on
unchanged to everyone in the room, **the sender too**, as some of it takes effect only when it comes
back. The server says who plays, and when the game is over.

```
Room_OrderTypeLetsGameStartTetris           from the host's client: names and teams by seat
    Room_OrderTypeLetsGameStartOkTetris     the names without those who watch: the game starts
    Room_StartNewGameToC + Room_OrderTypeStartNewGameTetrisToC    who has unlimited hold and next
relayed messages
Room_OrderTypeIWillDieTetris                a player is out, with its figures; relayed as well
    Room_OrderTypeMiniGameReportTetrisToC   to it, if its place is certain by now: its new 내공

when all are out:
    Room_OrderTypeMissionCompleteTetrisToC  to who has accomplished one
    Room_OrderTypeGameInfoToC               1 and 0, only if the game does not count
    Room_GameReportToC + Room_OrderTypeGameReportTetrisToC        the new records and days
    Room_OrderTypeLetsGameEndTetrisToC      the result board
    then TP and records as in section 7
```

- Without item T10005 a player sees two of the six next pieces: the client shuts the other four places
  five seconds after `Room_StartNewGameToC`. The start opens them again, so it has to come first.
- A client says `IWillDie` once: when its player's field is full, when it is the last one in, or when
  somebody has finished the race or the painting. Then it waits for the server, however long.
- The order at the end matters: the board shows the progress to the next grade by the report before
  it, and takes the player's old 내공 from what the lobby was told last.
- Three seconds into a game the host's client asks by `Room_OrderTypeGameInfoToS` whether it counts. A
  game that was over by then does not; no other needs an answer.
- A game between teams with too few lines ([`RULES.md`](RULES.md#games)) does not count either. The
  host's client judges that for itself (0x005721F3) and tells the others by
  `Room_OrderTypeAbnormalEndTetris`, but only after the last `IWillDie` has come back.
- Who sits out sees a player's field only if that player's client sends it, and it does when it gets
  kind 3 of the watch mode. Ask on its first piece for those already in the room. When someone joins
  during a game, ask the active players who have already placed a piece to send their fields to
  that seat.
- A Happy Cube that a player won comes as `Room_GaeaGameValueSvcKorToS`, with a value named
  `HappyCubeEvent`.

### Shared piece seed for capable clients

This extension uses the normally empty `cells` vector for Item and No Item games on No Map.
A capable client sets `Room_EnterRoomToS.k52e` to `tet4-bag-v1`. The host can offer a seed
in `Room_OrderTypeLetsGameStartTetris.cells` as four ASCII bytes `T4Q?` followed by a little-endian
u32. The server accepts one start per match. When every participant supports the extension, it
mixes the host's offer with a fresh server-generated u32 and sends `T4Q!` plus the resulting u32
in `Room_OrderTypeLetsGameStartOkTetris.cells`.

The desktop launcher's optional adapter requests `launcher: "tet4-bag-v1"` at account
login. The server records capability on the issued ticket and uses it when the desktop
enters a room. A desktop host can send the original empty start vector. In that case the
server supplies the seed itself. Only participants receive the confirmation.

Only the confirmed tag enables the shared bag. A client starts an empty, round-local bag with
that seed and consumes the Tet4 CRT stream only when drawing a piece. The CRT step is
`state = (state * 214013 + 2531011) mod 2^32`, with output `(state >> 16) & 0x7fff`.
Append IDs 0–6 in order when empty, then remove the entry at `output % remaining`. The normal
ten-piece queue, hold and effects still determine which drawn piece is played.

An unmodified desktop participant does not offer this capability. With any legacy participant
the server leaves the game on local piece generation. The launcher adapter reads the start
confirmation after deserialization (0x45871b), consumes it at the next local bag reset
(0x57d020), and uses a separate CRT state for the bag index (0x4e792b). This leaves other
consumers of the original C runtime RNG on the original stream.

The shared seed determines the same base queue for all participants. A client that reads it can
also predict the queue, so this is not server-side validation or limited preview enforcement.

## 10. Single Mode

```
Room_OrderTypeAutoEnterSingleModeRoomTetrisToS      the button
    Room_OrderTypeAutoEnterSingleModeRoomTetrisToC  the request again, with the game socket
Channel_CreateRoomToS                               its options are empty: take the button's
    Channel_CreateRoomToC                           room 0, limit 1; it is on no list
then the game socket as in section 8, and for every game:
Room_StartNewGameToS
    Room_StartNewGameToC + Room_OrderTypeStartNewGameTetrisToC    the game starts
Room_OrderTypeSingleModeGameReportTetrisToS         the result
    Room_OrderTypeSingleModeGameReportTetrisToC     the player's records in this mode
```

## 11. Profiles and the shop

- **A profile** (a double click on a player, or the buttons 미션, 엠블럼 and 호칭):
  `Channel_OrderTypeGetDisplayMemberInfoTetrisToS`. Its `_TetrisSchoolInfo` (`name`, `rank`)
  is drawn as "No school" and "--" when empty, or the name and "No. N" when `rank` is at least 1
  (0x0047C1D0). The client has no message to set either; the server keeps them per player.
- **An emblem or a title** is shown by `Channel_OrderTypeChangeDisplayMemberInfoToS`, whose answer goes
  to everyone, and thrown away by `Channel_RequestDeleteEmblemToS` or `Channel_RequestDeleteAliasToS`.
  Each deletion has its own reply. Its dialog removes the item only on success
  (0x004568F0 and 0x00456630).
- **Another nickname**, with item T10020: `Channel_CheckUserIdToS`, then
  `Channel_OrderTypeChangeUserIdTetrisToS`, each twice. The client keeps records by name, so its own
  has to follow the answer. For the others the old name goes and the new one comes.
- **The shop** asks for goods, inventory and points (`Shop_Get…ToS`). **Buying**:
  `Shop_RequestCanPurchaseToS`, then `Shop_ReqBuyProductToS`, whose answer has `result` 0 and `status`
  "C"; after it the player's TP and inventory. **A gift** is the same with `gift` 1 and a receiver, whom
  `Channel_CheckCharacterIdExistToS` has found before.
- **The gift box**: `Shop_RequestUseGiftToS` puts a gift to use. T10021 and T10022 are bought as a gift
  to oneself with the message "ExceptionItem": the client lists that among the items, with a button
  to start it. **A Happy Cube** is opened by `Shop_RequestUseHappyCubeHammerToS`.
- **A club** is a product with `monthly` 1. `Shop_ResponseCanPurchaseToC` says what comes off its price,
  the inventory has the `membership` and the payments, `Shop_RequestReserveSurrenderToS` ends it with
  the days paid, or takes that back.
- **What runs out**: the client counts the time down, but asks for the inventory only once. So the
  server sends it, the player's day and its emblem and title when an item ends or a day begins.

The code of a product is `P`, a letter, `0`, two letters, a number and a period: `PU0HT10003D007` is
seven days of the item `T10003`. The client has names, pictures and descriptions in its
`Tet4/Shop/Data/ShopDataList.xml`, and the prices from the server.

## 12. Friends, whispers and guilds

Friends and whispers go through Hangame's messenger, a service of its own (`CasualComm.dll`), which is
gone: its address, `gms.hangame.com`, is fixed (0x004D4D90). But this `Tet4.exe`, the fans' build,
takes a program on the same computer in its place (0x00659AB0 to 0x0065A2A8). Here that is the
launcher (`tools/friends.py`), which has the rest from the server, in lines of JSON
(`tet4server/friends.py`).

Before the client starts, the launcher writes `social.runtime.bin` into its folder: "HSM1", the number
of a window (u32), and 16 bytes of its choice, the session. From then on

- **what the player does** comes to that window: WM_COPYDATA, `dwData` "HSM1", 597 bytes:
  u32 what, session, char name[64], char text[513]. The window answers 1.
  What: 1 ask to be friends, 2 remove a friend, 4 whisper `text`, 5 accept a request, 6 decline it;
  0x63: the client has read the file whose number (u32) `text` begins with;
- **what is new** goes into `social.response.bin`, for which the client looks every 100 ms: "HSM1",
  session, u32 number, u32 kind, u32 size, record. A number counts once. The next record has to wait
  until the client has read this one, and then the file has to go.

| Kind | | Record |
| ---: | --- | --- |
| 1 | a friend, new or changed | char key[21], name[21], name[21], u8 0, char gender; at 0x44 u32 rating, char '1' online or '0'; at 0x4A u16 room (0: the lobby, above 100: Single Mode), char channel_id[31], options[16]; 0x7C bytes |
| 2 | no friend any more | the same |
| 3 | a whisper | char key[21], name[21], receiver's key[21] and name[21], text[4096] |
| 4 | a player asks | char key[21], name[21], text[21], '0', gender, 21 bytes 0 |
| 5 | not any more | the same |
| 6 | the player has asked `name` | as 1 |

The client reads the first file once, as it enters the lobby, and of the second only what has its
session. So two clients of one folder can share both, if their programs take turns: each makes a file
only when there is none, and removes only its own. A record of kind 0 does nothing but be answered,
which tells that the client has the window's number.

A request whose window the player closed with the cross stays in the client's list, and the same one is
then ignored (0x0065A1AE). To ask again it is taken away by kind 5, and comes back with another key and,
as the list goes by names (0x004D9310), another name: with a blank at its end.

The key tells friends apart. `options` are the room's: the client lets nobody follow a friend into a
friends' room, by the 7th of them, so the launcher leaves that out. The column 위치 shows the text that
begins at the 2nd.

The client asks this program for nothing else. So it cannot block a player, nor set who may whisper
(`/r`, `/f`, `/a`), and the buttons below the list of friends stay off; and it learns of no failure,
which therefore comes as a whisper from `[Friends]`.

**The fields of a game that the player sits out.** They go through files in the client's folder, too, as
the fans' build has it (0x00666000, 0x0066E527; `tools/watch.py`). Numbers are u32 if nothing else is
said, a field has 10 × 20 cells from the top left one, and a piece 4 × 4. A cell is the number of a tile,
up to 66, 0 for none.

`observer-own.runtime.bin`, 372 bytes, the client writes every 32 ms while its player plays:
"HOC2", its process, a number that grows, the seat, the field, the falling piece, its x
and y (i32), the six next pieces, the one on hold, u8 items[12], u8 how many, u8 (not known), 2 bytes 0, and
the number again. If the two differ the file is not whole.

`observer-frame.runtime.bin`, 3328 bytes, the client reads as often, if it sits the game out: "HOV2", the
process that it is for, a number that is another one for each game, not 0, how many players, and then

| at | for each of six players | |
| --- | --- | --- |
| 16 + 360 *i* | char name[32], as it stands above the field; u8 seat, u8 out, u8 place or 0, u8 0, the field, the six next pieces, the one on hold, u8 items[12], each one more than in the other file | the field has the falling piece in it, with 128 more where it would land, and tile 47 all over once the player is out |
| 2176 + 192 *i* | char name[32], title[64], 내공[64]; grade, team, the falling piece, its x and y | |

The keys 1 to 6 choose whose field is the big one; the choice goes into `observer-selection.runtime.bin`
(0x00666000). While there is such a file the client shows no other fields, so the launcher writes it only
when it has those of all who play; two seconds after the last one they disappear. The client tells its
process as the sender of its messages, in `wParam`.

The launcher of a player sends the field, the server passes it on to the launchers of those who sit
that game out, and answers when there is nobody. The web client sends the same bytes by itself. A player
who has neither leaves the others with the small fields that the clients make by themselves.

The fans' build reads two more files that this launcher does not write: `observer-list.runtime.bin`
("HOBS") and `observer-departure.runtime.bin` ("HOD1") name people who watch on the fans' web site.

**Guilds** (길드). To the client a guild is a text of 2 to 20 bytes that a player's data have, its own
from when it enters the channel (0x6011C440). The tab 길드 lists who has the same one, and has a chat
for them. All else was on Hangame's web site.

**Schools** (학교). A player's school is only shown on its profile: `_TetrisSchoolInfo` has a name
and a rank in the school (`rank` 0 prints "--"). Hangame's event page registered it; the client has no
message for it. The server's launcher line takes `{"op": "school", "name": "Seoul High", "rank": 3}`
next to `guild`; the operator can also use `tet4server.admin set-school`.

**Web pages.** The client has their addresses from a file in its folder, without which it does not
start. Its name is `k126e`, `k87e` unless that is in it already, and `3.cfg` (0x60105490): here
`tet4server40123hgc3.cfg`, with another number for each game. Of what the file does not name, a click opens nothing.

| `[URLs]` | |
|---|---|
| `ids=` | the log-in, by way of which every page opens: it gets the account as `strmemberid`, `k111e` as `strpassword`, and the page's address as `nxtURL` (0x60156A10, 0x00528B70) |
| `gdhome=`, `gdurl=` | what the flag beside the player's name opens in Internet Explorer: the first for one without a guild, the second, with `?guildid=GUILD`, for its members (0x6090D5A0) |
| `gdtitle=` | asked for a profile, with `&guildid=GUILD&gameid=TET4&size=86`: the answer, in cp949, is the guild's name, a comma and the address of its mark, a GIF of 86 × 86 (0x00496470). If there is none the client has its own |

The launcher writes this file, answers at these addresses while the client runs (`tools/pages.py`), and
tells the server which guild the player entered. The button 충전 of the shop opens a page of
`bill.hangame.com` (0x00544420), also by way of `ids`, which therefore can answer in its place.

## 13. What the client does alone

Nothing is needed from the server for:

- pieces, items, lines sent, the countdown, the places while a game lasts;
- quick join (바로입장): the fullest room that waits, without a password (0x6090CD70);
- whether to offer the host a start: with two players and two sides at least, and no team of two or
  more beside players without a team (0x00576FD0). The server also checks these conditions on start;
- how often a player may hold: 5 times a game, 6 in a plus room, 7 in a super room, without a limit
  with the item (0x00591BD0);
- the vote about sending a member away;
- giving the room the kind that a new host's items allow (`Room_AlterRoomToS`, 0x004FEAA0), and leaving
  a plus or super room after a game in which the host's item ran out (0x0045AD70);
- refusing, in its own words, what the player may not buy: too little TP, the wrong grade or gender, a
  mission not accomplished, no slot left (0x00543D20, 0x00543CB0);
- refusing another room when those of the day are used up, a password without the item for it, and
  a friends' room (친구끼리방) to all but the invited: in its list the host's friends get the room with N
  for F;
- Happy Cubes in a game: in 4% of the games, or 5% with emblem T20041, one may fall, and then the O
  piece of each bag is one with 4%, until one was *(code: 0x004C49D0, 0x004E7840)*. With `p189` 1 to 4
  in the start string, a developers' build, every O piece is one;
- opening Ultra after 500 games, or with item T10006 (0x00460230).

## 14. What this server leaves out

Known, and with its layouts in `messages.txt`:

- **Real money.** The `currency` HANCOIN is the original's second one, for goods whose code has HT where
  others have TT. The catalogue of the fans' build has their prices in TP. A purchase answered with
  `result` 0, `status` "R" and an address in `notice` opens that page in the window of the button 충전
  (0x005573F0).
- **Arenas by grade.** The client knows fourteen (0x005DCC80), and tells a player who gets no 내공
  because its grade does not fit (`no_rating` on the result board) *(code)*. But the fans' build has one
  only: in its list, `tet4hgc.hsp`, and in the window for choosing, which it made to end after the first
  (0x004B2BC7, 0x004B3117, 0x004B31E8). So item T10007, which opens the next higher one, is of no use.
- **A gift for a player who comes back** after a long time: `Channel_GaeaPrizeDataSvcKorToC`, `event`
  0x111. How long that was is not known.
- **Coupons.** The client hides their tab (0x00526710), and the buttons in it open addresses of
  Hangame's site that are fixed (0x005207B0).
- **No games from midnight to six** for players under 16, a law of Korea from 2011 to 2021. A first number
  of 2330 in `Channel_ShutdownTimeToC` is the warning, and with 0 the client ends.

This client has no way to watch a room from the lobby, and no button for the speed level, whose place
the watch mode took. And the fans' build shows the medal of the grade in the lobby and in rooms, where
the original had the emblem that the player chose (0x00659880): only the profile shows that one.
