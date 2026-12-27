# The Tet4 protocol

What the 2012 Hangame Tetris client (`Tet4.exe` 1.3.4) speaks, written so that a
server can be built from this document and [`MESSAGES.md`](MESSAGES.md) alone.
MESSAGES.md lists every one of the client's 233 messages field by field; this
document tells how they fit together, what the fields mean, what the client does
with each reply, and what is known of the features this server does not
implement.

Every fact carries its evidence:

- **wire**: seen in bytes captured from the real client;
- **live**: observed in the running client against this server (it accepted a reply
  and went on, or a debugger breakpoint was hit);
- **code**: read from the decompiled client, not yet confirmed in a live run.

Addresses are image addresses in the unmodified 1.3.4 client (`Tet4.exe` at
0x00400000, every DLL at its preferred base). They appear only here and in
[`DEBUGGING.md`](DEBUGGING.md); the server's code describes behavior instead.

**Contents.** 1 The client and its services · 2 Wire primitives · 3 TPack · 4 The
channel directory · 5 The secure socket · 6 Frames, batches and layers · 7 Entering
a channel · 8 The lobby · 9 Rooms · 10 Games · 11 The shop, items and profiles ·
12 Accounts · 13 Not implemented · 14 What the client sends · 15 Corrected
conclusions

## 1. The client and its services

`Tet4.exe` is started as `Tet4.exe "<bootstrap>"`. The bootstrap is
`metp://<cds host>:<cds port>//go/go;` followed by `key:length=value` fields joined
by `&` (the template is in `tools/client.py`). Those the client goes by: **live**

| Field | What it is |
|---|---|
| `k3e`; `k8e`, `k300e` | the account; its login ticket (32 characters), twice |
| `k602e` | the TPack port |
| `k22e`, `k140e` | the game, `TET4`, and the arena to enter, `0015A` (section 4) |
| `p189` | the build: 0 or absent the live game, 1 and 2 the developers', 3 and 4 the alpha test. In those every O piece is a Happy Cube (section 10.6) |
| `p139` | not 0: another copy of the game may run at the same time |
| `k126e` | the file with the addresses of Hangame's pages (section 13, real money) |

It also carries member fields under the keys the member rows use (`k10e` 31,
`k11e` M, `k13e` 1000000, `k31e` 1360, `k37e` 999999), which look like age, sex,
money and ratings; nothing the server sends depends on them. The distribution's
.NET launcher `h-tetra.exe` only builds this string and starts the game; it has no
protocol code (its online mode wraps the same streams in a TLS tunnel). **code**

The client then talks to four services, in this order:

| Service | Transport | Port | What for |
|---|---|---|---|
| TPack | plain frames | 10454, the bootstrap's `k602e` | a first login step (section 3) |
| CDS | plain frames | 15000, the bootstrap's URL | the channel directory (section 4) |
| Channel | secure socket | from the directory (15001) | lobby, rooms, shop, profiles |
| Game | secure socket | from the room replies (15002) | one room and its games |

The unmodified client connects to three hard-coded TPack hosts
(`tpacksvr.tp.casual.hangame.com` and its `dev-` and `alpha-` variants, at file
offsets 0x1F9520, 0x1F9544 and 0x1F956C) and never reaches another TPack server:
the launcher (`tools/client.py`) makes a copy with those names pointing at the
server. **live** Everything else follows from the bootstrap and the replies, so a
server can run on any host. A player's own launcher (here `tools/client.py play`) logs in
to the server's account service first and puts the ticket in the bootstrap
(section 12).

**Keys and speed.** This `Tet4.exe` (the fan-patched 1.3.4) reads
`.\controls.runtime.bin` from its folder when it starts (Tet4.exe 0x006591E0): 276
bytes, `"HTC2"`, u32 version 1, u32 DAS (at most 1000 ms), u32 ARR (at most 500),
256 bytes indexed by DirectInput scan code, and u32 SDF (at most 500), the numbers
little-endian. The game first sets its own keys (0x004D0550), then for each table
byte below 22 maps that key to the action: 0 none, 1 left, 2 right, 4 soft drop, 5
hard drop, 6 hold, 7 rotate clockwise, 8 counterclockwise, 9-14 item targets 1-6, 15
use item, 16 discard item, 17 item order (Tab), 21 help (F1). ARR 0 moves straight
to the wall; SDF 0 drops straight down. Without the file it keeps its own key
presets, DAS 145 ms and ARR and SDF 33 ms. **code**; **live**: a hard drop moved to
H took effect and Space no longer dropped. The launcher writes it into its copy of
the game (`tools/client.py`, `controls_runtime`).

Every channel has its own channel and game sockets; this server gives channel n
ports 15001 + 2(n − 1) and 15002 + 2(n − 1) (`tet4server/config.py`).

## 2. Wire primitives

Integers are big-endian: `u8 u16 u32 u64`, signed `i32 i64`, and `f32` (IEEE 754).
A string is a u32 byte count and the bytes, with no terminator or padding; its text
is CP949 (Korean). A vector is a u32 element count and the elements; a structure is
its fields in order. A frame, on every socket, is a u32 byte count and the body.
**wire**

Every message body starts with its u32 message ID. A nested structure has no ID of
its own: its Deserialize sets a "nested" flag that skips the ID (`Channel_RoomInfoToC`
is its ID followed directly by a `_RoomInfo`). **live**

## 3. TPack (TPackClientConnector.dll)

Plain frames, one message each. A request is `u32 id | str method | u32 context |
...`; the reply echoes the method and the context. **wire**

| Request | ID | Reply | ID and fields |
|---|---|---|---|
| `TPACK::Connector::Impl::Connector::AuthSession` | 0x0CF7BD9A | AuthSession | 0x0A36B7BA: `str method · u32 context · str · str · i32 result` |
| `TPACK::Connector::Impl::Connector::LoginTPack` | 0x0B60835A | LoginTPack | 0x05E78E3A: the same, then `str · i32 · i64` |

Result 0 with empty strings is accepted (`tests/test_tpack.py` holds replies the
client accepted, byte for byte). **live** Other requests get no reply. Accounts are
not checked here: the channel checks the ticket (section 7).

## 4. The channel directory (CDSClientConnector.dll)

Plain frames. `CDS_ReqSelect` 0x05740F6A: `u32 id | u32 transaction | str table |
...`, the table `COMMON`. `CDS_AnsSelect` 0x08D1A6DA: `u32 id | u32 transaction |
i32 error | [str] columns | [[str]] rows`. **wire**

- The transaction must be the request's: the client looks the pending request up by
  it (0x100153A0) and otherwise logs `no tid in wait queue` and gives up after 20
  seconds. **code**
- The client reads a channel's address by column position, not by name (HgModel3
  0x60903600): column 3 is the host, column 4 the port. **live**: with the host in
  column 2 the client dialed 0.0.58.153, which is `inet_addr("15001")`.
- Columns `GameID SubID ChannelID ChannelIP ChannelPort ChannelName MaxMember
  MaxRoom MemberCnt`; one row per channel: `TET4 0015A TET40015A<nnn> <host> <port>
  자유서버<n> 300 100 <players now>`. The lobby's 경기장 변경 opens the list of the
  channels with their counts, for which the client selects the directory again, and
  takes the player to another. **live**
- `SubID` is the arena (경기장): a code of four characters and a letter. The client
  knows fourteen codes (0x005DCC80): 0015 왕초보, 0005 초보, 0000 입문, 0010 아마추어,
  0020 시니어, 0030 세미프로, 0035 프로, 0040 마스터, 0050 챔피언, 0060 로얄, 0080 천상,
  0085 절대신, 0090 자유, 01D0 연습. Its own list of arenas (`tet4hgc.hsp`) has one,
  `0015A` 자유서버1, which is the one to use: in the practice arena, `01D0A`, no Happy
  Cube falls and the client says that games are not reflected in the records.
  **live**
- The client starts in a channel of the arena that its launch string names (`k140e`;
  HgModel3 0x60903600), and enters none when the directory has no such arena. Among
  several it picks one itself (0x60903110): one of the three fullest that are between
  10% and 75% full, by chance, the likelier the more free places; if there is none, one of
  the three fullest below 10%. **code**

## 5. The secure socket (HgSock3.dll, CHgSecureSocket)

Both the channel and the game socket. Before any frame each side sends a 48-byte
key share; after it every byte is encrypted, each direction with its own state.

### 5.1 Key exchange

A share's plaintext is 24 random u16 (GenerateKey 0x606041D0: `rand() % 0xFFFF`),
read as twelve little-endian u32 and TEA-encrypted in six 8-byte blocks under the
fixed key `21F72C9D CAE2A54B DE8F1DCA 97D23A1C`. TEA here is the standard
32-round cipher (delta 0x9E3779B9, the sum added before each round's two halves):

```
for 32 rounds: sum += delta
               v0 += ((v1 << 4) + k0) ^ ((v1 >> 5) + k1) ^ (sum + v1)
               v1 += ((v0 << 4) + k2) ^ ((v0 >> 5) + k3) ^ (sum + v0)    (all mod 2^32)
```

The client sends its share first and accepts any share back. Both sides decrypt
both shares and compute the master key `master[i] = client[i] ^ server[i]` over the
twelve plaintext u32 (MakeKey 0x606042C0). **wire** The key is fixed, so anyone who
sees both shares can decrypt the session.

### 5.2 Stream cipher

Each direction has a cipher state: an 8-byte chain, an 8-byte block (two u32) and
an MT19937 generator seeded with `init_by_array` (the reference mt19937ar.c):

| Direction | Chain and block from | Generator key | Client object |
|---|---|---|---|
| client to server | `master[6..7]` | `master[8..11]` | send context `this+0x13C` |
| server to client | `master[0..1]` | `master[2..5]` | receive context `this+0x140` |

The chain starts as the block's two u32, little-endian; the keystream is the next
two generator outputs, little-endian. For byte j (0-7) of each 8-byte step:

```
out = in ^ chain[j] ^ keystream[j]
chain[j] = the plaintext byte (in when encrypting, out when decrypting)
```

After the eighth byte the block is TEA-encrypted under the key `(chain0, chain1,
chain0, chain1)` (the chain's two little-endian u32), the result is the new block
and the new chain, and two more generator outputs form the next keystream. The
state carries over from frame to frame (filters 0x606057A0 and 0x60605900, seeding
0x60605A70, generator 0x60605B20). **wire**: the first frame of a capture decrypts to
`AuthToS` (`tests/test_cipher.py`); **live**: the client decrypts the server's
frames.

The cipher dominates a server's CPU: one TEA encryption per 8 bytes per recipient,
and news for the lobby goes to every player in it. The blocks of one stream depend on
each other, but the streams do not: `encrypt_all` (`protocol/cipher.py`) runs TEA for all
the recipients of a message at once, each in a 64-bit lane of one big integer, five times
faster for a room of six and thirteen times for a hundred players.

### 5.3 A stale notice before the key exchange

The client opens the game socket twice for one room (section 9.5). If its first
connection is keyed before it handles the reply that replaces it, the first
connection's "connected" notice fires on the second one, whose `EnterRoomToS` then
goes out in the clear, before the share; the client enters twice and an MFC error
(`알수 없는 오류가 발생했습니다`) follows. **live**, in about half of the runs while
the server answered shares at once. The server answers game-socket shares after
0.2 seconds, so that the client drops the first connection unkeyed; **live**, every
run since. A plain frame before a share is recognized by its `XLBP` magic (bytes
4-7) and ignored: no reply, since until the exchange the client takes the first 48
bytes it receives as the server's share.

## 6. Frames, batches and layers (HgCom3.dll)

### 6.1 Frames

On a secure socket a frame is `u32 length | "XLBP" | batch`, encrypted as a whole;
the length counts the magic and the batch. **wire**

### 6.2 Batches and layers

A batch carries one message type in up to four layer slots:

- Sending (PC_ConvertM2X 0x601204A0): each filled slot follows one 4-byte
  `LayerAlignment` (ID 0x09D0057A, no fields) per empty slot before it; trailing
  empty slots are left out. **code**; the Single Mode request arrives after three
  markers. **wire**
- Receiving (PC_ConvertX2M 0x601206E0): for up to four slots, the client peeks the
  next u32. A marker is consumed and the slot is empty. Otherwise the first real ID
  is looked up once (an unknown one ends the batch) and the type's converter for
  this slot's layer runs, reading the message's own ID and fields; a slot without a
  converter consumes nothing, so its bytes are read again for the next slot. **code**

So the pair (ID, layer) identifies a message, a batch cannot mix message types, and
each slot's body must be exactly what that layer's converter reads, or the next
slot is read from the wrong place. The layers are the Metp header's: 0
`TT_XDR_PLATFORM` (HgCom3's generic messages), 1 `TT_XDR_SERVICE` (the Korean
services), 3 `TT_XDR` (Tetris). **code**

### 6.3 Converters, keys and extension classes

The client registers one converter per (ID, layer): HgCom3 its generic messages at
layer 0 and its Korean-service ones at layer 1 (0x60121A40 calls), Tet4.exe its
Tetris messages at layer 3 (FUN_0045B410, the shop's at FUN_005424A0). Tet4.exe
also replaces HgCom3's layer-0 converters of `Channel_CreateRoomToC`,
`Channel_GameJoinRoomToC` and `Channel_DeleteMemberToC` and registers the Gaea
messages at layer 1. MESSAGES.md gives each message's layer from these tables.
**code**

A converter turns a message into key/value pairs for the UI: `k3e` the member,
`k42e` the room number, and so on. The keys a field has are recorded in the catalog
(`name:type=key`); the same key may mean different things in different messages,
and in a vector the keys are numbered per element (`k3e0`, `k3e1`, ... with the
count under another key). **code**

Some classes are **extensions**: the client receives them under another message's
ID, in that message's batch, at their own layer. Their own class IDs never travel.

| Extension | Rides under | Layer |
|---|---|---|
| `Channel_OrderTypeGetMemberInfoTetrisToC` | `Channel_GetMemberInfoToC` | 3 |
| `Channel_OrderTypeGetMemberListTetrisToC` | `Channel_GetMemberListToC` | 3 |
| `Channel_OrderTypeAddMemberTetrisToC` | `Channel_AddMemberToC` | 3 |
| `Room_OrderTypeStartNewGameTetrisToC` | `Room_StartNewGameToC` | 3 |
| `Room_OrderTypeGameReportTetrisToC` | `Room_GameReportToC` | 3 |
| `...SvcKorToC` (ten classes) | the message of the same name without `SvcKor` | 1 |

The Tetris ones are registered at 0x0045B410 under the generic IDs; the SvcKor ones
are filled into empty layer-1 slots by HgCom3 (`Room_StartNewGameSvcKorToC` is
converter 0x60147870 under `Room_StartNewGameToC`). **code**; the Tetris ones the
server sends are **live**.

### 6.4 Names and IDs

Message names are the client's class names from MSVC RTTI without `Cmd_`
(`Cmd_Channel_CreateRoomToS`): `ToS` messages go to the server, `ToC` messages to
the client, and the in-game `Room_OrderType...Tetris` messages without a suffix go
from one client through the server to the others in the room. Each class's ID is
the constant its constructor stores; field layouts come from each class's
Serialize and Deserialize functions (extracted for all 233 into
`tet4server/protocol/catalog.py`). Two layouts were wrong in the extraction and are
corrected there: `AuthToS` and `AuthToC` open with a `_KeyType` (`u64 · str member
· u64 · str · str game`), the only two messages that embed one. **wire**: the
codec reproduces a captured `AuthToS` byte for byte.

## 7. Entering a channel

The client's sequence on the channel socket, all at layer 0 unless marked: **live**

```
AuthToS                          -> AuthToC
Channel_GetUserIdByMemberIdToS   -> Channel_GetUserIdToC (in the first channel only)
Channel_EnterChannelByUserIdToS  -> Channel_EnterChannelToC
                                    Channel_GetMemberInfoToC + its Tetris extension (0 and 3)
                                    Channel_OrderTypeDayCntInfoTetrisToC (3)
(a batch of one LayerAlignment marker: nothing to answer)
Channel_GetMemberListToS         -> Channel_GetMemberListToC + extension (0 and 3)
Channel_GetRoomListToS           -> Channel_GetRoomListToC
Item_GetItemStateToS             -> Item_GetItemStateToC
                                    Shop_GetShopInfoToC (3) within a second (section 11.1)
Shop_GetInventoryInfoToS (3)     -> Shop_GetInventoryInfoToC (3)
Channel_OrderTypeGetDisplayMemberInfoTetrisToS (3, kind 4)
                                 -> Channel_OrderTypeGetDisplayMemberInfoTetrisToC (3)
```

The server announces the newcomer to the others as it answers the entry (section 8.1).

**AuthToS** carries the account (`key.member`), the game and the ticket, the
bootstrap's `k300e`, with the method `TicketAuthByMemberId`. **wire** **AuthToC**'s
`login_result` (k161e) 0 lets the client in; any other value stops it at an empty
`알려드립니다` notice (converter 0x6013F8B0). **live** With accounts, the server checks
the ticket, answers 1 for a bad one and closes the connection.

**GetUserIdToC** answers the account's name with the nickname its player goes by, in
`member` (k3e); Msg_GetUserId (HgModel3 0x6090FFE0) stores it as GData `k601e` and
copies it to `k602e`, which every later request uses as "me". The two are the same
until the player changes the nickname (section 11.6). The client asks once: in another
channel it sends AuthToS with the account's name again, and then EnterChannelByUserIdToS
with the nickname it knows. **live**

**EnterChannelByUserIdToS** names the member, `TET4`, an empty sub id and the
channel's ID from the directory, and the client version `7.8` (`k149e`). **wire**
**EnterChannelToC**'s keys follow its fields in order; converter 0x60139620
maps string 3 to `sub_id` (k23e) and string 8 to `channel_id` (k24e), which
Msg_FillChannelInfo (0x609077E0) stores and the later requests send back; `result`
(k1e) must not be `v2e` (0x60111AC0). `sub_id` is the arena, by whose rules the client
plays from then on. `room_size` (k62e, the second number) is the
number of seats in a room: _UpdateRoomMembers (0x60911D00) seats a room's members
by it, and with 0 no member is ever seated, so every player stays in the waiting
room for the others. The server sends the arena and channel ID of its directory, and
6. A full channel answers `result` `v2e`. **live**

**GetMemberInfoToC** at layer 0 must carry the member id first: Msg_AddMember
creates the client's own member record from it, and SGlobalInfo::MyData() finds
that record by `k602e`; without it MyData() is null and entering a room faults.
The member list cannot stand in for it (Msg_FillMemberList skips the own row while
MyData() is null). Its layer-3 extension is the player's Tetris profile with the
emblem and title lists (section 11.5) and the missions (section 10.5): the Single Mode
scene reads the profile's three record lists every frame and faults at 0x00461E9D
without them. **live**

**DayCntInfoTetrisToC** (layer 3) is what the player did today and holds: `rooms`
created and `rooms_allowed`; `tp`, what its games brought, and `tp_goal`, the day's
goal, from which a room's TP panel draws its bar; and a byte each for a PC방
(`pc_room`), plus and super room host, unlimited hold and next. The bytes make the
player's rooms plus and super rooms: without them the client closes such a room of its
own in the middle of a game. The create dialog shows the rooms ("%d개/%d개 (EVENT +2개
보너스)") and creates one while some are left, or with a room-host item or a PC방
(FUN_00491830); with none left it offers the room host item to buy. The original
allowed 5 a day (the client's Season 2 pages: "1일 5회까지 무료 개설 가능!"), and the
server sends 7 for the two more of that text. It goes out on entering a channel and a
room, and whenever something of it changes. **live**

**GetItemStateToC**, sent empty: without it the client leaves the channel
(`ExitChannelToS`) about three seconds later. **live**

**Channel_CouponCountToS**, when the client asks, is answered with
**CouponCountToC** at layer 1, where HgCom3 registers it, `coupons` (k434e) 0.
**live** (At layer 0 it works too: that slot has no converter, so its bytes are
read again as layer 1.)

Received without a reply: `Channel_TicketReissueToS` (game, member, ticket),
periodically; the session goes on. **wire**

## 8. The lobby

### 8.1 Members and presence

**GetMemberListToC** (layer 0) holds one `_MemberInfo` row per player in the
channel; its layer-3 extension the players' Tetris profiles in the same order.
Msg_FillMemberList (0x60908F60) reads each row's fields in order; `member` (k3e) is
the name shown, and `room` (k151e, the 21st field, kept at CMemberData+0x338) the
room the player is in, 0 in the lobby: the list shows it, and accepting an
invitation finds the inviter's room by it. The rows the client accepted set `k7e`
to the member id again and `k11e` to `M`. **live**

A player entering is announced to the others with **Channel_AddMemberToC** (a row
with the channel's identity) and its Tetris profile at layer 3, leaving with
**Channel_DeleteMemberToC**. **live**

### 8.2 Chat

Lobby chat is **Chatting_HanChatStringToS** on the channel socket: a `_HanchatFormat`
whose `member` is the sender and `text.message` the line. The server sends it to
everyone in the channel as **HanChatStringToC**, the sender included (the client
shows its own line from the echo), with `member` set to the sender's real id.
Room chat is **Chatting_ChatStringToS** on the game socket, passed to the room as
ChatStringToC the same way. Whispers (`/w name`) stay in the client: nothing is
sent. **live**

### 8.3 The room list

**GetRoomListToC** lists `rooms` as `_RoomInfo` and `room_count` (k51e). Msg_FillRoomList
(0x60909BE0) reads `room_count` rooms, not the vector's length, and a later
**Channel_RoomInfoToC** only updates a room already listed (SetRoomInfo
0x6090A650 looks the number up), so the server lists all 100 slots, an empty one
with only its number. **live**

`_RoomInfo`: `room` (k42e) the number 1-100, `title` (k45e), `limit` (k66e) the
players allowed, `private` (k68e) 1 with a password, `options` (k46e), `state`
(k47e), `creator` (k116e), `host` (k50e), `playing` (k143e), `players` (k48e) as
`_MemberInfoShort` (member and seat), `watchers` (k49e), and `k127e` and `k200e`,
which the server sends back as the creator's request had them. The client turns the
players into `k48e` (the count) and `k3e<i>`/`k43e<i>`, from which
_UpdateRoomMembers seats them and records each member's room. **live**

States (`state`): 0 an empty slot (double-click creates a room there), 1, 2 and 4
joinable, 5 watch only. The server reports 4 while a room waits and 5 while it is
full or playing. Quick join (바로입장, HgModel3 CChannelLobbyModel::Msg_AutoEnterRoom
0x6090CD70) is the client's own: it picks the fullest room in state 4 that is
neither private nor playing and joins it (section 9.4). **live**

Every change to a room (created, a member in or out, its settings, a game started
or ended) goes to everyone in the channel as `Channel_RoomInfoToC`; a closed room
as its slot, empty again (`room` and state 0). **live**

### 8.4 Reports

The report button (신고) of the lobby and of a room opens a form once someone has
chatted: the reporter picks a player among the chat's speakers and a reason. It
sends **Channel_ComplaintSvcKorToS** on the channel socket, or
**Room_ComplaintSvcKorToS** on the game socket, both at layer 1: `game_id`,
`reporter`, a number (0), `reason` (the reason's label, CP949, e.g. `욕설`), `chat`
(the lines the reporter's client shows, each `_ChatInfo`: `member`, `time` as
`2026/11/16 17:54:27`, `text`, a number) and `reported`. The client then tells the
player the report was received, without waiting for a reply. **live**

The server keeps a report, with the connection's own member as the reporter, the
last 50 chat lines and at most one report per player every 10 seconds
(`config.REPORT_*`): logged, and with a database stored in its `reports` table;
`tools/reports.py` lists them for the operators.

### 8.5 Visiting a player

게임 같이하기, in the menu that a right click on a member opens, takes the player to
that member's room (Msg_VisitFriend, HgModel3 0x6090F270): the client selects the
directory again, looks up the arena there (`k140e`, its own) with the channel (`k24e`)
and the room of the member's row (`k42e`), and sends **Channel_GameJoinRoomToS** by
itself (section 9.4). For a member in the lobby it only refreshes the list of channels.
**live** The arena has to be found: when a server gives an empty `sub_id` on entering,
the client clears its channel list, and the room list's 입장 buttons do nothing until
it is started again. **live**

## 9. Rooms

### 9.1 Room settings

The room requests (`Channel_CreateRoomToS`,
`Room_OrderTypeAutoEnterSingleModeRoomTetrisToS`, `Channel_AutoEnterRoomToS`) carry the
settings (Serialize 0x004A18F0): **live**

- `room` (k42e): the slot asked for, 0 or 0xFFFFFFFF for any;
- `password` (k67e), empty for an open room;
- `title` (k45e), CP949;
- `options` (k46e): a mode letter, the map and flags — `Y000MNN` item battle,
  `N000MNN` no items, `R` race, `S` survival (its maps are `smquery1`), `H` painting
  (its map is `shadow`; the Shadow messages are its), `X` a custom board (the cells
  of LetsGameStart) — and `S` at index 4 for a Single Mode room (`N000S`). **code**
  for the letters (the map loader's switch, Tet4.exe 0x004AB626). The map is the
  second character; the client's scenes switch on the first (DoExActive 0x004FDBC0;
  with options empty the room scene stays null, fault at 0x004FE2D5). `F` at index 6
  (`S000MNF`) marks a friends room (친구끼리방, the create dialog's check box, which
  excludes a password): the client leaves it out of quick join (0x004F9632), refuses
  to enter it from the room list or by visiting a member ("친구끼리 방이라 방에 입장할
  수 없습니다"), and its 초대하기 button copies a tetris.hangame.com invitation link,
  a page that no longer exists. Invitations (section 9.7) still bring players in;
  **live**
- `limit` (k66e): players asked for (the create dialog offers 2 to `room_size`);
- `k127e`, `k200e` (`G` in captures; the create path checks an `S` there against
  an item, HgModel3 0x6090C638) and `k69e`: sent back as they came;
- `game_id`, `sub_id`, `channel_id`: the channel's identity, as EnterChannelToC gave it.

The server keeps a room's player limit between 2 and 6, and 1 for Single Mode.

### 9.2 Creating a room: the create dialog

The create dialog (Msg_SetCreateRoomReturn, Tet4.exe 0x004CA230) sends
**Channel_AutoEnterRoomToS** with `room` 0xFFFFFFFF. The reply
**Channel_AutoEnterRoomToC** only reports success (`result` "" or `v2e`; HgCtr3
0x6020A4B0 acts on failure alone); the **Channel_CreateRoomToC** after it makes the
client connect to the game socket. **live**

**Channel_CreateRoomToC** (Tet4.exe converter 0x00441E90): `failcode` 0, `result`
"", `member`, the new `room` number, the settings, the player `limit`, the channel
identity, and the game socket in `game_host`/`game_port` (k52e/k53e): the host is the
string right before the port (with it one string earlier the client reconnected to
an empty host, its own machine). Failure: `failcode` 1 and `result` `v2e` (no free
slot). **live**

### 9.3 Single Mode's room

The 싱글모드 button (Tet4.exe 0x0049D0A0) sends
**Room_OrderTypeAutoEnterSingleModeRoomTetrisToS** at layer 3: the settings with
options `N000S`. **wire** The reply (layer 3, Deserialize 0x00443080, converter
0x00445F60) sends the request back with `member` empty, `room` 0, `result` "" (`v2e`
fails) and the game socket; Msg_ConnectGameServer (0x60914950) connects to it.
**live** The client then sends **Channel_CreateRoomToS** with an **empty** options
string, a title and `k200e` `G`; **wire** the server gives the room the options of
the Single Mode request (with empty options the client fails to enter the room),
answers CreateRoomToC with `limit` 1, and sends the creator alone its RoomInfoToC:
a Single Mode room is never listed to others. When it closes, the creator's slot is
freed with an empty RoomInfoToC, or the old title stays in that player's list.
**live**

### 9.4 Joining

From the room list (or quick join) the client sends **Channel_GameJoinRoomToS**
(`member`, `room`, `password`). **GameJoinRoomToC** (Tet4.exe converter
0x00442130) carries the room's settings and the game socket, or `failcode` 1 (no
such room, or the player was sent away from it), 2 (wrong password) or 3 (full or
playing) with `result` `v2e`. **live** The client then enters on the game socket.

### 9.5 The game socket: entering a room

The client opens the game socket twice for a room: the first reply naming it starts
a connection (`connGameSvr`), and CreateRoomToC closes it and connects again
(CSwitch2LobbyController::Net_Channel_CreateRoom, HgCtr3 0x6020A170). The secure
socket reports a connection only once keyed (CHgSecureSocket::OnReceive 0x606040C0
posts 0x7E9), and the report sends EnterRoomToS (Net_Game_SocketConnect
0x6020A020); see section 5.3. **live**

```
Room_EnterRoomToS    -> Room_EnterRoomToC, Room_AddMemberToC for every member
                        (and Room_AddMemberToC for the newcomer to the others)
```

**Room_EnterRoomToS** (Serialize 0x6012AD90): `room`, the settings, `role` (k57e, `v4e`),
`seat` 0xFFFFFFFF, `member`, and the client's own address and port in `k52e`/`k53e`.
**wire** The game socket carries no ticket: with accounts, the server accepts the
member only while it is logged in on a channel connection from the same address.
**Room_EnterRoomToC** (converter 0x6013C940): `failcode` 0; a refusal sends 1 with
`result` `v2e` and the server closes the connection. **live**

**Room_AddMemberToC** (Deserialize 0x6012FC50, converter 0x6013A060): `host` (k50e),
`seat` (k58e), `member` (k3e), with `k7e` the member and `k11e` `M` as in the lobby
rows, and `role` (k57e): `v4e` for a player, `v5e` for a spectator. The client counts
the room's players by it (GetPlayerCount, HGF5V 0x60A0AC50), for the vote to send one
away (section 9.6) and for the places of the boards in an item game of three or six in
teams (0x0057AEC0). CGameLobbyModel::Msg_AddRoomMember (0x60915600) seats the player in
the game (CTetMainBody::AddGamer; without a player, starting faults at 0x004E0A00) and
copies the counts k26e-k31e into MetpInfo 3 and 7, which the lobby view reads when the
player leaves (HGF5V 0x60A06080; without them it throws `CMetpParserRet.Get()::NoValue`
and the client quits). **Room_GetMemberListToC** seats players too but sets neither, so
the server never sends it. **live**

### 9.6 In the room

- **Room_AlterRoomToS** (`room`, `title`, `password`, `options`): the host changes
  the room; the members get **Room_GetRoomInfoToC** and the lobby RoomInfoToC.
  Single Mode sends an empty one before every game, which is ignored. **live**
- A map choice of the host comes as two messages. First
  **Room_OrderTypeMapSetTetris** (layer 3, converter 0x00458880): `seat`, the map's
  `name`, its 200 `cells`, `random` and two bytes; the server passes it to the others,
  whose waiting boards show the map. Then **Room_OrderTypeMapSetTetrisToS** (from the
  map packet 0x00425560): `seat`, `place` (the map's place in the client's list),
  `random` (1-3: a random map of that kind) and two bytes; the host also sends this
  one alone when a member joins. The others get **MapSetTetrisToC** (converter
  0x00445E90, applied by 0x00576790), which names the map; the client loads it from
  its encrypted map files, and clears the board when it cannot (an empty name). The
  server learns a place's name from the preview before it and from game starts
  (LetsGameStart carries the host's map name and place), and does not send a choice
  whose name it does not know, which would clear the preview. **live**
- **Sending a member away** (추방하기, in the profile that a double click on the member's
  card opens) is the host's, between games. With two players in the room, or when its own
  player holds super room host or plays from a PC방, the host's client asks at once with
  **Room_ReqBanishMemberToS** (`member`); otherwise, in a plus room too, it lets the room
  vote first (0x004BFCD0), by two messages that the server only passes on:
  **Room_OrderTypeRequestBanishMemberTetris** (who asks, whom to send away, 10 seconds)
  opens everyone's ballot, and with empty names closes it;
  **Room_OrderTypeResponseBanishMemberTetris** carries a member's yes or no. Each client
  counts. With as many yes votes as the players less two the host's client asks; a no, or
  10 seconds without an answer, rejects it in everyone's chat. A player can be put to the
  vote three times. The member sent away gets **Room_ReqBanishMemberToC** (converter
  0x6013E0B0), leaves as with the exit button, and cannot rejoin (GameJoinRoomToC
  `failcode` 1). **live**
- **Room_ExitRoomToS** (the 나가기 button) → **Room_DeleteMemberToC** (`host`,
  `seat`, `member`) to everyone in the room, the leaver included: for the leaver
  Msg_DeleteRoomMember (0x60915FC0) disconnects the game socket and returns to the
  lobby. `Room_OrderTypeSetSpeedLevelTetris` follows (layer 3, no reply), then the
  client closes the socket. If the host leaves, the next member in seat order hosts, and
  its client changes a plus or super room to the kind its own items allow (AlterRoomToS).
  **live**
- The 나가기 button is dim while the client's own player plays. Closing the window then only
  makes a reservation (나가기 예약): the client leaves by itself about five seconds after
  the game. Only a lost connection takes a player out of a running game. **live**

### 9.7 Invitations

The 초대 button lists the lobby's players; inviting sends
**Channel_InviteGameToMemberToS** (`member` the inviter, `room`, `message` the
invitation's text — `Would you play with me?` by default; the client fills it from
key k65e — and `target`). **wire** The target gets **InviteGameToMemberToC**
(`member` the inviter, `room`, `title`, `password` (k67e), `message`) and a dialog
with the room and the inviter's profile. Accepting or declining, it answers
**Channel_ResponseInviteGameToS** (`member` itself, `inviter`, and a byte keyed k64e,
0 either way); accepting, it then sends GameJoinRoomToS by itself. The server passes
the answer to the inviter as **ResponseInviteGameToC**, which closes its waiting
dialog. A target that cannot be asked (not in the lobby, or already in a room) is
answered at once with k64e 1. **live**

### 9.8 Watch mode (관전 모드)

A member who presses 관전 모드 sits the games out and watches them, until pressing it
again. All of it travels in **Room_OrderTypeSetSpeedLevelTetris** (layer 3: `seat`,
`value`, `sequence`, `kind`), by code that the fan patch added to the client (0x0065A3D0
and after): **live**

| `kind` | From | Meaning |
|---|---|---|
| 0 | a client | the room's speed level, passed on to everyone |
| 8 | the button | the client's own `seat` wants to watch (`value` 1) or play (0); `sequence` counts from 1 to 255. Repeated every three seconds until acknowledged |
| 9 | the server | the request with this `sequence` has arrived |
| 2 | the server | whether the client's own player watches (`value`) |
| 6, 4 | the server | the seats that watch and the seats that wait for the next game, as masks in `seat`; with 4, whether a game runs (`value`). The boards are marked 관전중 and 대기중 as the 4 arrives |
| 3 | the server | asks a playing client, with its own `seat`, to send its board to the member in the seat `value`: it answers with BasicData |
| 5 | the server | the host may start again |
| 7 | the server | on entering a room: clears what the client kept of its last one |

The host's client names the watchers in LetsGameStartTetris like the others. The server
takes them out, and answers 5 when that leaves fewer than two sides. A client whose
player is not named starts no boards (0x0057AEC0), and draws others' pieces (0x004E3350)
only on a board it was sent: so on each player's first piece the server asks its client
(3) for the board on behalf of the members outside the game. Those wait there, without
practising, and play from the next game on.

## 10. Games

### 10.1 Starting a game

`Room_StartNewGameToS` (`k59e` `v6e`; CTetSingleMainBody::Start 0x00460DD0 →
CF5GameWnd::SendStartNewGame, HGF5V 0x60A09D70) from the Single Mode player starts a
game; a multiplayer game starts by the host's LetsGameStart (section 10.2).
**Room_StartNewGameToC** goes to every member: at layer 0
the bare ID (HgCom3's converter 0x6013EE70 reads nothing more), through
Net_StartNewGame (HgCtr3 0x60207880) to CF5GameWnd::Evt_OnStartNewGame (HGF5V
0x60A090D0); at layer 3 its extension, each member's `_UseAbleItem` (`member`,
`hold` unlimited hold, `next` more preview pieces; 0x00459BD0). **live**: the game
starts. (An earlier form put the Korean-service member list at layer 0: the game
started, but by the converter tables the layer-3 slot was then read from the wrong
place. **code**)

### 10.2 Multiplayer

```
Room_OrderTypeLetsGameStartTetris (host, layer 3)
                     -> Room_OrderTypeLetsGameStartOkTetris to everyone in the room
in-game messages (layer 3), passed unchanged to everyone in the room, the sender included
Room_OrderTypeIWillDieTetris (layer 3), from each player out, passed on
when all are out     -> Room_OrderTypeMissionCompleteTetrisToC (3) to who accomplished one
                        Room_OrderTypeGameInfoToC (3) if the game does not count
                        Room_GameReportToC + Room_OrderTypeGameReportTetrisToC (0 and 3)
                        Room_OrderTypeLetsGameEndTetrisToC (3)
                        Shop_ChangePointInfoToC (3) on each player's channel socket
                        Channel_OrderTypeRefreshMemberToC (3) of each player to the channel
```

**LetsGameStartTetris** (registered for receiving at 0x00458570): `kind`, `map` (the
host's map name, CP949; `노맵` for none), `place` in the map list, `cells` (200 bytes:
a custom board, copied when the mode letter is X), two unknown numbers, `players`
(the six seats' members, empty for free seats; those in watch mode are named too, and
the server takes them out, section 9.8) and `teams` (one byte per seat: 1 to 3 for A to
C, 0 for none).
**LetsGameStartOkTetris** carries the same fields without `kind`; every member starts on
it (FUN_004586B0 stores the map name, the cells, the players by seat), and the client
never sends it itself. **live** The client lets the host start with two sides or more:
not alone, not with one team, and not with a team of two beside single players
(0x00576FD0). **code**

**The in-game messages**, which Tet4.exe registers for receiving at layer 3 under their
own IDs, go to everyone in the room unchanged, the sender included: pieces
(`PolyMinoPut`, `PolyMinoPutPiece`), garbage, combos, items (use, send, steal, reflect,
...), boards (`BasicData`, `SwitchMatrix`), the map sync and speed level, team settings,
and the like (MESSAGES.md lists those marked "passed on"). Fourteen of the client's
handlers skip a message from its own seat (0x006475A1), which only a server that returns
it makes necessary; the others count on it. Without its own copy a client whose player
finished a race plays on (**IAmClear** ends the game for each client that receives it,
0x00589110), the item that switches two fields leaves its user's as it was
(**SwitchMatrix**, 0x00576CB0), and the player's own lines are missing among the events
(**GarbageSend**, **Combo**, **ItemUse**). **live**

**Who is out.** Each client plays its own field and reports its player out with
**IWillDieTetris**, once: on topping out; in a race, when somebody finishes; in a
painting, when somebody finishes or the time is over; and as the last one in,
once the players still in are all of one side. A player who leaves the room is out too.
When everyone is, the game is over: the client waits for the server to say so, however
long. **live** The message carries the player's statistics, which the client alone
counts (0x004E1689; **live** for those with a name in MESSAGES.md):

- `out`: 0 for a player still in when somebody finished the race, the finisher included;
- the T-spins, the tetrises and two unknown numbers;
- `lines` cleared, `speed` (평속: lines a minute), `max_combo`, `attack_lines` sent to
  the others and `attack_speed` (공속: the same a minute; 0 but in item and no-item games).
  A race has its goal, the blocks to clear, in `attack_lines`;
- `cleared`: the lines in survival, the blocks in a race;
- `time` in milliseconds until the player was out or finished (0 in item and no-item
  games);
- `percent` (up to 1) and `skips`: a painting's part done and pieces skipped;
- the client's own new averages of both speeds and its best combos.

**Places.** The client's judge (CTetJudge; places at 0x005714F0) shows everyone's place
during the game and writes the final ones among the events, and the server's board has to
agree with it (`domain/game.py`):

- the last player in wins, and the others follow in the reverse order of going out;
- a finished race (0x005887D0) puts those still in ahead of who had topped out, by the
  blocks cleared, most first. In a race that nobody finishes, going out decides;
- a painting (0x0056CE70) goes by whole percents, then whole seconds, then skips;
- a team's members all take the place of its best one, in a race by the team's sum;
- equal results share a place, and the next place follows without a gap: 1, 2, 2, 3.

**live**, but for a painted painting and a race in teams (**code**).

**The end.** Room_GameReportToC (layer 0: `members`) goes first, with its extension
**GameReportTetrisToC** (layer 3: `room`, `reports`; converter 0x0045B070), which checks
the room number and gives the seats their new records and TP. Then
**LetsGameEndTetrisToC** (converter 0x00459B20; CTetMainBody slot 15, 0x005796C0) opens
the result board from one `_TetrisGameReport` per player, winner first, and closes it
five seconds later; without reports it closes after two. The board takes the player's
progress bar and new grade from the records, so the other order shows the old ones.
**live** Its columns depend on the mode (0x00405600, `Images/endingL_back.png`):

| Mode | Columns after place, name, grade and 내공 |
|---|---|
| Item, no items | 평속 `speed`, 공격라인수 `attack_lines`, 공속 `attack_speed`, 최대콤보 `max_combo` |
| Survival | 평속, 삭제라인수 `cleared`, 게임오버타임 `time` (none for the winner) |
| Race | 평속, 삭제블럭수 `cleared`, 기록: `time`, or what is left of the goal in `attack_lines` |
| Painting | 달성률 `percent`, 스킵횟수 `skips`, 소요시간 `time` |

and TP last. `grade_name` fills the grade column, `team` colors the row, and
`super_bonus`, `plus_bonus` and `speed_bonus` show as "+n" beside the 내공 with a badge
each (0x00406A20); there is room for three digits of 내공 and two of a bonus
(0x00406550). `grade` and `grade_after` are the grade before and after (LEVEL UP or
LEVEL DOWN), `rating` and `rating_after` the 내공; `reward_tp` and `rewards` write the
congratulations for a new grade; `no_rating` says that the grade does not fit the arena,
so there was no 내공, and `void` that the game did not count (인원이 맞지 않아 게임이
무효처리되었습니다). **live** but for `rewards`, `speed_bonus` and `no_rating` (**code**).

**A void game.** **GameInfoToC** (`judged`, `counts`; 0x00446370) with 1 and 0 calls the
game void, which the client says over its board; the server sends it before the reports of
a game that does not count (section 10.4), and marks every report `void`. Nothing is
needed for a game that counts, nor for the empty **GameInfoToS** that the host's client
sends three seconds into each game. **live**

### 10.3 Single Mode

```
Room_StartNewGameToS                         -> Room_StartNewGameToC (0 and 3)
Room_OrderTypeSingleModePolyMinoPutTetrisToS (3), one per piece, no reply
Room_OrderTypeSingleModeGameReportTetrisToS (3) at game over
                                             -> Room_OrderTypeSingleModeGameReportTetrisToC (3)
Room_GameReportToS                           (HgCom3's generic report; no reply needed)
  Enter or 다시도전: StartNewGameToS again; ESC or 확인: the mode selection
```

**SingleModeGameReportTetrisToS** (FUN_00461CC0 → 0x00461770, Serialize
0x004623A0): `member`, `sub_id`, `channel_id`, `room` (as a string), `mode` (0
Marathon, 1 40 lines, 2 Ultra), `value` (the score; in 40 lines the time in 1/100 s,
the main body's timer at +0x240) and `completed` (40 lines cleared; always set in
the other modes). **live**

**SingleModeGameReportTetrisToC** (Deserialize 0x00443BB0, converter 0x00450940):
`member`, `result` 0, a `_TetrisMemberGameReport` the client ignores (sent with the
member only), and the mode's new standing, a `_SingleModeInfo`. With result 0 the
client takes it as the mode's records, updates the profile (FUN_00432360) and shows
the result screen (0x0045CB30). **live**

`_SingleModeInfo` (Deserialize 0x004596D0): **live** for each field's effect

- `mode`: 0, 1 or 2;
- the u32 after it only enters the 40 lines best-time display (FUN_00461E70); 0;
- `values` and `dates`: the best results, best first, as the 내기록 tab shows them
  (FUN_00461FA0 shows the dates as they are; the server writes `YYYY.MM.DD`). The
  client always reads five and compares a finished game with the first, so there
  are always five, 0 for an empty place. Higher scores are better; in 40 lines
  lower times are, and only cleared runs count. Game over shows NEW RECORD by the
  client's own comparison (FUN_00461CC0);
- `rank` and `ranked`: the player's place among everyone's bests and the number of
  players with one; the result screen shows the rank and a percentage from them
  (`%d`, `%0.2f`), the right panel the same;
- `result`: this game's score or time (FUN_0045CA20, 0x0045C200);
- `plays`: games played in the mode. FUN_00460230 adds every mode's plays to the
  multiplayer games (MyData +0x130, +0x134, +0x138); Ultra opens at 500, or with
  item T10006.

### 10.4 내공, TP and records

**Grades.** The client has the grades (등급) in a table of its own (Tet4.exe 0x00643838,
26 rows of 36 bytes), each from its lowest 내공: 초보 0; 평민 하, 중 and 상 1000, 3500, 6000;
중수 8700, 11600, 14800; 고수 18300, 22000, 26000; 영웅 30000, 32000, 35400; 지존 39000,
42800, 47200; 초인 52200, 57600, 63500; 패왕 70000, 제왕 71000, 마왕 72000, 초급신 73000,
중급신 74000, 상급신 76000, and 절대신 80000 to 300000. Messages carry the grade as its
index 0-25 and the name as text. The client picks medals and icons by the index, and
draws the progress bars, in the lobby and on the seats, from the 내공 within the grade's
band: a new player has 0 내공 and an empty bar. **live**

Where the record goes (each field placed by a probe of distinct values, **live**):

- Member rows (`_MemberInfo`, `Channel_AddMemberToC`) and seats (`Room_AddMemberToC`):
  `plays` k26e, `wins` k27e, `losses` k28e, 내공 `rating` k31e (the lobby's own panel,
  the member list, the seat card and the invitation dialog), the grade name k32e (the
  list's 등급 column, the panel and the seat card) and its index k33e (the medals).
  The exit dialog's totals for the session are a later score report's values less the
  row's at login; its 내공 line compares the report's k30e, so k30e carries 내공 too.
- The member info dialog (`GetDisplayMemberInfoTetrisToC`): `basic`
  (`_BasicMemberInfo`) gives 내공 with the grade name ("1100(초보)"), wins and losses
  (the dialog shows their sum and the rate), the age, 평속 and 공속 in thousandths and
  the best combo; the Tetris profile gives the best grade's name, the best win streak
  (최다연승) and the school. The current grade's medal is drawn from `basic.grade` or
  the profile's `grade`, the best grade's from `basic.best_grade` or the profile's
  `best_grade` (not told apart): the server sets each pair alike.
- The result board (`_TetrisGameReport`, section 10.2): `rating`/`rating_after` and
  `grade`/`grade_after`, the record before and after the game.
- `Room_GameReportToC` (`_MemberScoreReport`): the records after the game, in the
  order of the member row's keys, which the seats show. Its extension
  `GameReportTetrisToC` repeats DayCntInfo's fields for each player: `tp` is the "Today"
  of the room's TP panel, and `tp_goal` fills its bar.
- **Channel_OrderTypeRefreshMemberToC** (`member`, `plays`, `wins`, `losses`,
  `rating`, `grade_name`, `grade`, a number; converter 0x00446CE0) updates a member's
  row, and the player's own panel for its own record; **RefreshMemberToS** (`member`)
  asks for one.

The best combo and the average speeds of a record come from the statistics the clients
report (section 10.2). The averages take in no-item games in which the player cleared five
lines or more, over at most 100 earlier games for 평속 and 10 for 공속, as the client
reckons them for itself (its IWillDieTetris carries both, 0x004E1689). **code** The server
keeps its own, so it leaves the client's question for them
(`Room_OrderTypeAvgAttackSpeedTetrisToS`) unanswered.

**내공 for a game.** The client shows what the server sends; it has no formula (its judge
takes in everyone's 내공 at the start, 0x00571F20, and nothing reads them). Its notices tell
the original's rules:

- 초보 to 고수 win 내공 in every place, 영웅 to 초인 lose only in the last one, and from 패왕
  on every game gives and takes (30 March 2010, `April/bg_LvNotice_01.png` to `03`);
- the host wins 20% more with plus room host, 50% more with the super pack or from a
  PC방 (22 April 2010, `PopupCreatRoom.png`);
- in March 2011 the basic amounts "changed greatly", and a bonus for 평속 was added
  (`201103_step_bg.png`): it does not say how much.

Two recordings of the original ([one](https://www.youtube.com/watch?v=oXihc5tuE4M),
[two](https://www.youtube.com/watch?v=v_4iwqAFT1M)) show 30 results of games of four to
six players, each for himself and in teams. One formula gives all of them. Between a
player and each side (a team, or a player alone) placed ahead or behind passes, with N
players in the game and the sum over that side's players,

```
max(round(sum(55.6 + (the loser's 내공 - the winner's) / 912) / (N - 1)), 1)
```

which makes 11 for each pair of six equal players, 33 between two equal teams of three and
37 between two of two. (One against one it gives 56: not seen in a recording.) Panels
[recorded](https://www.youtube.com/watch?v=bnzZXseOoUI) in
[2013](https://www.youtube.com/watch?v=kCukE5DYaWM) show far larger gains, by a rule that
cannot be read from them.

This server goes by those rules and that formula (`domain/rating.py`). Below 영웅, where
the original's amounts are not known, a game brings 22 내공 and 22 more for each player
placed behind. Who leaves during a game wins nothing and loses 50 more than the place's
(a picture of the client's, `systemout_back.png`, announces an extra loss, though no code
shows it; the number is ours). 내공 time (T10021, T10022) doubles what is won. 내공 stays
between 0 and 299,999. The speed bonus is not given.

**TP for a game.** By the client's Season 2 page, TP comes by place at the end of a game,
with more for the host of a plus or super room and in a PC방; by its later notice
(`event_5month/tp_02.png`), up to 2,000 a day, and then 1 a game. How much a place
brought is known only here and there: 6 for the first of six in 2010, tens in 2013.
This server gives 10, and 10 more for each player placed behind; 10 more to a host with
plus or super room host (section 11.4); 5% more with the emblem 황금동전 (T20039) shown,
as its description says; and 100 for each grade reached for the first time, which the
board announces (the original gave TP and items). A new player has 1,000 TP, what the
season gave everyone in its first month.

A game counts with two players or more and 8 seconds played: one of 17 seconds counted on
the original, and the client itself reckons speeds over 8 seconds at least. The record is
kept with the wallet.

### 10.5 Missions (미션)

The server keeps the list of missions and says how far a player is in each: `missions`
(`_TetrisMissionMastInfo`: the number, `text`, `stars` of three, and in `benefit` the
codes of the `emblem` and `title` it opens) and `mission_states`
(`_TetrisMissionUserInfo`: the number, `progress` as text, and `state` 10 under way, 99
accomplished or 5 hidden). A player's own travel with its profile on entering a channel,
everyone's with GetDisplayMemberInfoTetrisToC for the 미션 tab, which leaves out the
numbers 16 to 19 and 24 (0x004885C0). The shop's catalog names the products that a
mission opens (`missions`, by the first product of a group): the shop marks them 미션
(0x0051F050) and refuses by itself to sell them before the mission is accomplished
(0x0054C090). **live**

A mission accomplished in a game is told to its player by
**Room_OrderTypeMissionCompleteTetrisToC** (`mission`, `text`; 0x00446BC0), before the
reports: a ribbon announces it, its state becomes 99, and a list of the new ones, with a
way to the shop, opens on leaving the room. **live**

The client's pictures show the emblems to be won but not the list. This server has the
four missions whose goal an emblem tells: a combo of 10 (T20017, title T30004) and of 13
(T20016, T30003), and 1,000 and 10,000 wins (T20020, T30008; T20019, T30007). The goals of
T20014, T20015, T20018, T20021 and T20022 are not known: these are sold without a
mission. The states follow from the record, so the record eraser (T10016) takes a mission
back, though not what was bought.

### 10.6 The Happy Cube (해피큐브)

Now and then an O piece is a Happy Cube. The client decides that by itself: in the live
build (`p189` 0) at most one falls in a round, drawn at 4% as the round starts (5% with
the emblem 주사위, T20041, shown) and then at 4% for every bag of pieces, and none in the
practice arena or in Single Mode; in the developers' and test builds every O piece is
one. **code**, both builds **live**. A player wins the cube by clearing two lines at
once that hold it: its client shows the cube, and reports it in
**Room_GaeaGameValueSvcKorToS** (layer 1: `values`, one of them named `HappyCubeEvent`
with the number). The server counts one a game for a player. The number of cubes to open
goes to the client as **Channel_GaeaPrizeDataSvcKorToC** (layer 1: `event` 0xDA,
`value`) on entering a channel and whenever a cube is opened. **live**

A hammer (T10015) opens one: **Shop_RequestUseHappyCubeHammerToS** →
**ResponseUseHappyCubeHammerToC** (`code` of the prize, `result` 0), and the prize waits
in the gift box (section 11.3). The client's catalog has free products for it (letters
FT); which prizes the original gave, and how often, is not known: here a prize's chance
is one over its price in the shop (`domain/goods.py`). **live**

## 11. The shop, items and profiles

All at layer 3 of the channel socket; Tet4.exe registers the shop's converters at
0x005424A0, which hand each message to CShopData, CShopInventory and the shop
windows. **live** unless marked.

### 11.1 Products

A product code is `P`, a kind letter, `0`, two letters, five digits and a period
(`Dnnn` days, `Hnnn` hours, `Cnnn` uses, `D000` and `U000` for ever); the inventory
item is `T` and the five digits: PU0HT10003D007 is seven days of T10003. The two letters
tell what the original asked for it: `HT` 한코인, Hangame's coins bought with money, `TT`
TP, and `FT` nothing. The client takes names, descriptions and icons from its own
`Tet4/Shop/Data/ShopDataList.xml`, and the prices from the server. Here everything is
sold for TP, at the original's number (`domain/goods.py`).

**Shop_GetShopInfoToS** → **GetShopInfoToC** (CShopData::SetShopInfo 0x0051C750):
`boards` (BDT001 tickets and clubs, BDT002 items, BDT003 emblems and titles, each
listing group codes), `groups` (a code and its products' codes; the client drops a
group none of whose products it knows), `products` (`code`, `currency` TP, HANCOIN
or WON, `price`, `per_piece` 1 for products with uses, `gift` 1 for the button 선물하기)
and `missions` (section 10.5). The free products are in it too, on no board: the client
names and draws gifts by them.

The client asks for the catalog when the shop opens (0x00527A50). But dialogs of the lobby
sell as well (room host when the day's rooms are used up, the private room item), and
without a catalog they close at once with "상점이 업데이트 되었습니다." (0x00528050). So the
server sends it unasked as the lobby opens, after GetItemStateToC: once for all who came
within a second, since its 16 KB take the cipher a while.

### 11.2 Buying

**Shop_ReqBuyProductToS** (`code`, `quantity`, `gift`, `receiver`, `message`) →
**ResBuyProductToC**: `result` 0 and `status` `C` complete the purchase in the buy
window (0x0054DEB0). Then **ChangePointInfoToC** (`kind` TP, `before`, `amount` after)
updates the balance shown, and the inventory follows. `Shop_RequestCanPurchaseToS` →
`ResponseCanPurchaseToC` with result 0 lets the buy window open.

The client words a refusal by itself before it asks: too little TP, too high or too low a
grade, a mission not accomplished (0x00543D20). A `result` other than 0 is a system error
to it ("일시적 시스템 오류로 작업에 실패했습니다", 0x00543030); the `error` text shows only
in the developers' and test builds, so the server sends none.

**Gifts.** 선물하기 opens a window that counts in 한코인: the original let only HT products be
given. It checks the receiver's nickname by **Channel_CheckCharacterIdExistToS**
(`member`) → **CheckCharacterIdExistToC** (`result` 0 if there is such a player, with its
`rating`, `grade` and `grade_name`), and then sends ReqBuyProductToS with `gift` 1, the
`receiver` and a `message`. The gift waits in the receiver's gift box.

### 11.3 Inventory and TP

**Shop_GetInventoryInfoToS** (on entering the lobby and from the shop) →
**GetInventoryInfoToC** (CShopInventory 0x005113B0): three `_Inventory` (items,
emblems, titles: `items` and `slots`), the gift box, the club membership, `points`
(`kind` TP and `amount`; the lobby shows TP from it) and the time `now`. An
`_ItemInfo` is `code`, `kind` T with `start` and `end` dates (`YYYYMMDDHHMMSS`,
parsed by 0x0052A710) or C with a `count` of uses. `Shop_GetPointInfoToS` (`kind`) →
`GetPointInfoToC`.

The gift box (선물함, `gifts`) holds `_GiftInfo`s: an `id`, the product's `code`, the
`sender`, the `message` and the date `received`. A gift whose sender is the player
itself is the game's own, such as a Happy Cube's prize. The client hides gifts older
than 365 days. **Shop_RequestUseGiftToS** (`id`, `code`) → **ResponseUseGiftToC**
(`result` 0) puts one to use, as if bought then, and the inventory follows.

### 11.4 Items

The client checks items by code itself: room creation by T10003, T10014, T10006 or a
club (FUN_00491830), Ultra by T10006. A game's items come in StartNewGameToC's Tetris
list (`_UseAbleItem`: `member`, `hold` for T10004 unlimited hold, `next` for T10005 more
preview pieces): Single Mode asks for it with StartNewGameToS, and the server sends it
to every member before LetsGameStartOk too, or a multiplayer game starts with the hold
limit of 5 whatever the player holds. **live** The server also acts on the room-host and
내공 time items in games (section 10.4). Clubs and packs put several items in the
inventory and give TP back.

The client's own product descriptions (Tet4/Shop/Data/ShopDataList.xml) say which
items act when bought; the server applies them then and keeps nothing in the
inventory: 내공1000플러스 (T10017) and 내공2000플러스 (T10018) add 1000 and 2000 내공,
for players up to 마왕; 내공초기화 (T10019) puts 내공 back to 0 and
전적지우개 (T10016) clears the record (wins, losses, streaks, combo, speeds), both
keeping the best grade. 내공 time (T10021, T10022) is for players below 초인. A changed
record refreshes the player's row everywhere.

### 11.5 Profiles, emblems and titles

**Channel_OrderTypeGetDisplayMemberInfoTetrisToS** (`member`, `kind`; on entering the
lobby with kind 4, and by the member info dialog and the 엠블럼 and 호칭 buttons) →
**GetDisplayMemberInfoTetrisToC**: the member, the Tetris profile, the missions, and the
emblem and title inventories, each `items` (`code`, `name`, `mission`), `shown` and
`slots` (4, and four more for each item T90002, for emblems, or T90003, for titles, up
to 40). The emblem list looks up the mission of any item whose mission is not 0xFFFFFFFF
and faults when there is none (0x004853C0): one that is for no mission carries
0xFFFFFFFF. In the Tetris profile (`_TetrisMemberInfo`) the string at +0x8C is the
emblem shown and +0xA8 the title. **live**

Showing one: **Channel_OrderTypeChangeDisplayMemberInfoToS** (`emblem`, `title`, both
sent, the one changed and the one kept; 0x004E8660) → **ChangeDisplayMemberInfoToC**
(`member`, `emblem`, `title`) to everyone in the channel. The lists' trash button:
**Channel_RequestDeleteEmblemToS** / **RequestDeleteAliasToS** (`code`) →
**ResponseDeleteEmblemToC** / **ResponseDeleteAliasToC** (`code`, `done` 1; converters
0x004568F0, 0x00456630): the list drops the item; if it was shown, none is, for
everyone. **live**

### 11.6 The nickname change (닉네임 바꾸기)

With the item T10020 in the inventory the lobby has a button 닉네임바꾸기. Its dialog states
the rule (Hangul 2 to 6 syllables, letters and digits 4 to 12, no symbols or swear
words); the client refuses by itself a name under 4 or over 12 bytes and swear words,
and insists on the check: **live**

```
Channel_CheckUserIdToS (0)               -> Channel_CheckUserIdToC (0)
Channel_OrderTypeChangeUserIdTetrisToS (3)
                                         -> Channel_OrderTypeChangeUserIdTetrisToC (3)
                                            Channel_GetMemberInfoToC + its Tetris extension (0 and 3)
                                            Shop_GetInventoryInfoToC (3)
```

The client sends both requests twice in a row. CheckUserIdToC (`member`, `error`,
`result`) says that the name is free with `result` 0 and no `error`.
ChangeUserIdTetrisToC (`old`, `member`, `message`, `result`) changes it with 0; otherwise
the client shows the `message`. From then on the client signs everything with the new
name. It keeps profiles by name, so the server sends the player its own again, and for the
others the old name leaves the channel and the new one enters it. (Sending the others the
same reply renames their rows, but the medals are lost; the Tetris extension of
AddMemberToC without the message itself crashes the client.) Later logins name the
nickname in GetUserIdToC (section 7).

## 12. Accounts

The client never sends a password: the ticket in its bootstrap is its proof. This
server's account service (not part of the client's protocol) listens beside the
directory: one JSON object per line each way, `{"op": "register" | "login", "name":
..., "password": ...}` → `{"ok": true, "ticket": ...}` or `{"ok": false, "error":
...}`. A launcher logs in, receives a 32-character ticket and starts the client with
it as `k8e` and `k300e`; AuthToS presents it. Tickets expire after 12 hours;
passwords are kept as scrypt hashes. The game protocol's cipher has a fixed key, so
a ticket can be read off the wire: run the account service behind TLS.

An account's name is also its player's first nickname. The two part when the player
changes the nickname: the account's name still logs in, and stays reserved, while the
wallet, the records and the presence go by the nickname (the table `nicknames`).

A player may be logged in once: entering a channel ends an earlier login of the same
account, in that channel at once and in the others within two seconds (they share
the database's presence table).

## 13. Not implemented

What is known of each feature the server leaves out, for whoever implements it.
MESSAGES.md has every layout.

- **Watching from the lobby** (관전). `Channel_ViewRoomToS` (`str · u32 · str`,
  presumably member, room and password); its reply `Channel_ViewRoomToC` mirrors
  GameJoinRoomToC's layout (settings and the game socket). A watcher would enter the game
  socket and receive the room's in-game messages without a seat;
  `Room_ViewerToPlayerToS`/`ToC` move a watcher into a free seat. **code** Members of a
  room can watch its games (section 9.8); nobody joins a room while it plays.
- **Choosing a first nickname** (`Channel_MakeUserIdToS`) and temporary ones
  (`Channel_OrderTypeImsiCharacterIdTetrisToC`): an account's name serves. **code**
- **Friends, whispers and blocking.** The 친구 tab, 친구추가 (add a friend), 귓말
  (`/w name`) and 귓말거부 (blocking) go through Hangame's messenger, CasualComm.dll
  (CasualNet: it asks a GMS server for a CMS address, then logs in to the CMS), a
  protocol of its own that neither this server nor its documents cover. Without it
  the 친구 tab shows "채팅 서버 점검" (chat server maintenance), a friend is never
  added, and a whisper is shown only to its sender. In the game protocol,
  `Channel_OrderTypeFriendMemberInfoTetrisToS` (`str · str`) → `...ToC` is a
  friend's profile. **live**
- **Coupons.** `Shop_GetCouponListToC` lists them; the server says that there are none
  (`Channel_CouponCountToC`). **code**
- **Real money** (한코인). The whole purchase is in the client; only the billing pages of
  Hangame's site are gone. Products with the `currency` `HANCOIN` are priced in 원, and
  the balance is the `HANCOIN` of the inventory's `points` and of `GetPointInfoToC`. The
  shop's 충전 button, and a purchase refused for too few coins, open a page in the
  client's own window (CBillingDlg, 0x005573F0; 540 by 540, Internet Explorer's engine):
  the latter when ResBuyProductToC has `result` 0, `status` `R` and the page's address
  in `notice`. Closing it, the client asks for the balance again
  (`Shop_GetPointInfoToS`, `HANCOIN`). The window goes to the address on the `ids=` line
  of a text file in the game's folder, with the page wanted as its `nxtURL`; the launch
  string's `k126e` names the file: `<k126e>3.cfg` when it contains `hgc`, as `urlhgc`
  does, else `<k126e>hgc3.cfg`. A page of one's own therefore needs no change to the
  client. **live**, with a test page and no money, under a Wine whose browser engine was
  completed for it: in an ordinary Wine the window stays blank, as it lacks two things
  that the client's own page there uses (setting `window.opener`, and `_parent` as a
  target). Not tried on Windows. The clubs were paid monthly:
  `Shop_RequestChangeLiqidMethodToS` and `RequestReserveSurrenderToS` (cancelling) with
  their replies. **code** This server takes TP for everything.
- **Arenas by grade.** The client's notices tell who played where: 왕초보 under 30 games,
  초보 the grades 초보 and 평민, 입문 평민 and 중수, 아마추어 중수 and 고수, 시니어 고수,
  세미프로 영웅 and 지존, 프로 지존 and 초인, 마스터 초인, 챔피언 패왕 and 제왕, 로얄 제왕 and
  마왕, 천상 초급신 and up; elsewhere a game brought no 내공 (the board's `no_rating`). This
  server has one arena for everyone, and its rules of 내공 go by the grade (section 10.4).
  Since the code of 자유서버1 is 왕초보's, the client's arena screen says that it is for
  players with fewer than 30 games, which nobody enforces. **live**
- **Rewards of a new grade.** `Channel_LevelUpRewardToC` (`[str] · u32`, items and TP):
  the original's are not known; the server gives TP in the game's report. **code**
- **The speed bonus** (평속 보너스) on the 내공 of a game: how much is not known. The board
  has its badge (`speed_bonus`). **code**
- **Room notices and states.** `Room_NoticeToS`, `Room_SetRoomStateToS`. **code**
- **Ghost check.** `Channel_DetectGhostToS`/`Room_DetectGhostToS` (`u32`) and their
  replies: Hangame's duplicate-client check. **code**
- **Operators.** `Notice_NoticeToC` (a notice to everyone), `Channel_ShutdownTimeToC`
  and `Room_ShutdownTimeToC` (a countdown), `Channel_BanishToC` and the
  `ReserveBanish` messages (sending a member out), `Channel_SendErrorToMemberToC`:
  could announce maintenance. **code**
- **Records and statistics.** Today's match counts (`TodayMatchInfo`), the mini game's
  report. **code**
- **Hangame's other services.** The SvcKor messages (avatars, the report terms,
  client options, memberships, the other Gaea promotions at layer 1) and HgCom3's generic
  room features (money, power and recovery items, zero-sum checks) are not part of
  this game. **code**

## 14. What the client sends

Values seen in traces of the real client (live), for the fields the server does not
interpret:

| Message | Fields |
|---|---|
| AuthToS | `key` (0, member, 0, "", TET4), ticket, method `TicketAuthByMemberId` |
| EnterChannelByUserIdToS | `k601e` 0, member, TET4, "", `TET40015A001`, `k149e` `7.8`, `k167e` 0 |
| GetRoomListToS | TET4, `0015A`, `TET40015A001`, without the trailing byte its Serialize writes |
| Item_GetItemStateToS | member, 1 |
| GetDisplayMemberInfoTetrisToS | member, `kind` 4 on entering the lobby |
| TicketReissueToS | TET4, member, the ticket |
| CreateRoomToS (Single Mode) | `limit` 6, `k200e` `G`, empty options, a random title |
| AutoEnterRoomToS (dialog) | `room` 0xFFFFFFFF, the options and limit chosen, `k200e` `G` |
| Room_EnterRoomToS | `role` `v4e`, `seat` 0xFFFFFFFF, the client's own address and port |
| StartNewGameToS | `k59e` `v6e` |
| GameReportToS | TET4, `0015A`, `TET40015A001`, the room as a string, `v11e`, 0, 1, the member's score, `v6e` |
| LetsGameStartTetris | `kind` 0, `노맵`, place 0, no cells, 0, 1, the six seats, flags 0 |
| SetSpeedLevelTetris | 0, 0, 100, 0 |

Messages whose reading the client does not check at the end may come shorter than
their Serialize: a server should read the fields it needs and take missing trailing
ones as zero or empty.

## 15. Corrected conclusions

Notes in this repository's history concluded otherwise on these points:

- k42e is the room number and k66e the player limit (an earlier note had k66e as
  the room number); the mode is in k46e.
- Rooms only reach the other clients when the room list has every slot and k51e says
  how many, and members only show in their rooms when EnterChannelToC gives k62e.
- CreateRoomToC's host is the string right before the port, and its options come
  from the Single Mode request, not from CreateRoomToS.
- RoomInfoToC has no second ID before its _RoomInfo.
- The Single Mode scene does not need Channel_AddMemberToC: it needs the Tetris
  profile in layer 3 of GetMemberInfoToC, and the game socket's Room_AddMemberToC
  seats the player.
- The "unknown error" after entering Single Mode is the first game connection's
  stale connect notice, not a reply the server got wrong.
- The lobby row `1 (0/100)` appears when the client refreshes the directory after
  abandoning a channel connection; it does not mean the channel was entered.
- AuthToS and AuthToC open with a `_KeyType` the extracted layouts lacked.
- StartNewGameToC's layer-0 slot is the bare ID; the member list once sent there is
  the Korean-service extension's (layer 1).
- In the invitations, k64e is a byte, sent 0 for both answers, not the inviter or
  a declined flag; the invitation's text travels in the request's third field.
- The bands of the grades start at 0 내공. An earlier note took each grade's upper end for
  its lower one, so that new players got 1000 내공 and a full progress bar.
- Clients do report their statistics, in IWillDieTetris, in every mode; the server need
  not count pieces and lines.
- In-game messages go back to their sender too: some of the client's handlers wait for
  them.
- The text of a refused purchase is not shown (section 11.2): the client words refusals
  itself, before it asks.
- No server message and no picture turns every O piece into a Happy Cube: the launch
  string's `p189` does.
- The client's visit to a player works once its arena is one that the directory lists.
- A plus room's host cannot send a member away at once: only super room host can.
