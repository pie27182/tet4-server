"""Every setting of the server and every fixed value of the client, in one place.

The first part holds this server's choices: addresses, capacity, timing, the TP
economy and the account rules. Change them freely.

The second part holds the client's own values: its identifiers, sizes and codes,
as the unmodified Tet4.exe 1.3.4 expects them. Changing one breaks the client.
docs/PROTOCOL.md gives the evidence for each.

The wire formats themselves (message IDs, field layouts and names) are in
protocol/catalog.py.
"""

# ====================================================================================
# This server's settings
# ====================================================================================

# --- Network -------------------------------------------------------------------------

HOST = "127.0.0.1"          # the address to listen on, unless --host says otherwise
TPACK_PORT = 10454          # the bootstrap string names it (k602e)
CDS_PORT = 15000            # the bootstrap's metp:// address names it
CHANNEL_PORT = 15001        # channel 1's channel socket; channel n's is 15001 + 2(n - 1)
GAME_PORT = 15002           # channel 1's game socket; channel n's is 15002 + 2(n - 1)
ACCOUNTS_PORT = 10455       # registration and login, with a database

# --- Capacity ------------------------------------------------------------------------

MAX_MEMBERS = 300           # players in one channel. Every lobby event (a player arriving,
                            # a room changing, a chat line) goes to all of them, so more
                            # players means more channels, not bigger ones.
MAX_CHANNELS = 99           # --channels, each a process of its own
MAX_FRAME = 1 << 20         # bytes in a frame: far above any message; stops garbage lengths
MAX_BACKLOG = 1 << 20       # bytes unsent to a client before it counts as stuck: cut off
MAX_ACCOUNT_REQUEST = 4096  # bytes in one account service request
MAP_PLACES = 1000           # map places whose names the server learns (the client has ~60)

# --- Timing (seconds) ----------------------------------------------------------------

GAME_HANDSHAKE_DELAY = 0.2  # how late the game socket answers a key share (PROTOCOL.md 5.3)
PRESENCE_CHECK = 2.0        # how often a channel looks for its players logged in elsewhere
RECORDS_REFRESH = 60.0      # how often a channel rereads everyone's records, for the ranks
CATALOG_DELAY = 1.0         # how long newcomers gather to get the shop's catalog together
ACCOUNT_TIMEOUT = 30.0      # how long the account service waits for a request
CHANNEL_START_TIMEOUT = 30.0  # how long the front waits for a channel process to listen

# --- Rooms ---------------------------------------------------------------------------

DAILY_ROOMS = 7             # rooms a player may create a day without a room-host item:
                            # Hangame's five, and the two more that the client's create
                            # dialog always announces (EVENT +2개 보너스)

# --- TP, the points players earn and spend -------------------------------------------

START_POINTS = 1_000        # a new player's TP: what Season 2 gave everyone as it opened
GAME_TP = 10                # TP for a multiplayer game, and as much again for each player
                            # placed behind. (Ours: on the original the first of six got 6
                            # in 2010, and a game brought tens in 2013.)
HOST_TP = 10                # more TP a game for a host with plus or super room host (the
                            # original gave more too: how much is not known)
GOLD_COIN_BONUS = 5         # % more TP a game with the gold coin emblem shown (GOLD_COIN)
DAILY_POINTS = 2_000        # the day's goal, the room's TP bar full; after it 1 TP a game,
                            # as the client's notice says
MIN_GAME_SECONDS = 8        # a shorter game is void. (One of 17 seconds counted on the
                            # original, and the client counts speeds over 8 at least.)
GRADE_REWARD = 100          # TP for each grade reached for the first time (the original
                            # gave TP and items: which is not known)
MAX_QUANTITY = 99           # products bought at once

# --- 내공, the multiplayer rating (domain/rating.py) -----------------------------------

PLACE_RATING = 22           # 내공 for a game below 영웅, and as much again for each player
                            # placed behind. (Ours: the original's amounts, which it raised
                            # in March 2011, are not known.)
LEAVE_LOSS = 50             # 내공 lost for leaving during a game, besides the place's. (A
                            # picture of the client's says so; the number is ours.)
SUPER_HOST_BONUS = 50       # % more 내공 a host with super room host wins (SUPER_HOST)
PLUS_HOST_BONUS = 20        # % more 내공 a host with plus room host wins (PLUS_HOST)

# --- Reports (신고) -------------------------------------------------------------------

REPORT_INTERVAL = 10.0      # seconds between two reports kept from the same player
REPORT_CHAT_LINES = 50      # the last chat lines of a report that are kept
REPORT_TEXT = 200           # characters kept of a name, a reason or a chat line

# --- Accounts ------------------------------------------------------------------------

NAME_PATTERN = r"[a-z0-9_]{3,12}"   # account names, a player's nickname until it is changed
PASSWORD_LENGTH = (8, 128)
TICKET_LIFETIME = 12 * 3600         # seconds a login ticket is valid
FAILED_LOGINS_PER_MINUTE = 10       # per client address; more are refused for a minute
SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)   # password hashing

# ====================================================================================
# The client's fixed values
# ====================================================================================

# --- Identifiers ---------------------------------------------------------------------

GAME_ID = b"TET4"           # the game, in the directory and in every channel request
ARENA = "0015A"             # the arena (경기장) every channel is in: the only one in the
                            # client's own list, tet4hgc.hsp (01D0A is the practice arena)
CHANNEL_ID = "TET40015A{:03}"   # a channel's ID: the game, the arena, the number
CHANNEL_NAME = "자유서버{}"  # and its name, after the arena's in that list
TICKET_LENGTH = 32          # the width of the bootstrap's ticket fields (k8e, k300e)

# --- Sizes ---------------------------------------------------------------------------

ROOM_SLOTS = 100            # numbered rooms in a channel's room list
SEATS = 6                   # players in a room
RATINGS = (0, 299_999)      # the 내공 the grades cover; a new player has the lowest
RECORDS_SHOWN = 5           # Single Mode results the client shows and keeps per mode
SINGLE_MODES = 3            # Marathon, 40 lines and Ultra: modes 0, 1 and 2
FORTY_LINES = 1             # the mode whose result is a time, lower being better

# --- Codes ---------------------------------------------------------------------------

FAILED = b"v2e"             # a reply's result string (k1e) for failure; empty is success

# A room's state in the room list (k47e). The client lets players join rooms in
# WAITING and only watch rooms in PLAYING; quick join picks the fullest WAITING room.
ROOM_EMPTY, ROOM_WAITING, ROOM_PLAYING = 0, 4, 5
PLAYER = b"v4e"             # a member's role in its room (k57e): one who plays, no spectator

# A room's options (k46e): the mode letter first (Y item battle, N no items, R race,
# S survival, H painting, X a custom board), the map and flags after it, and
# SINGLE_MODE at index 4 for a Single Mode room.
NO_ITEMS, RACE, PAINTING = b"N", b"R", b"H"
SINGLE_MODE = b"S"
SPEED_LINES = 5             # lines a player clears for a game to count for its average speed

# Room_OrderTypeSetSpeedLevelTetris carries the room's speed level, or by these values of
# `kind` the watch mode (관전 모드), in which a member sits the games out.
(WATCHING, SEND_BOARD, WAITING_SEATS, START_AGAIN, WATCHING_SEATS, WATCH_RESET,
 WATCH_REQUEST, WATCH_ACK) = 2, 3, 4, 5, 6, 7, 8, 9

# Why a room was refused (the failcode of CreateRoomToC, GameJoinRoomToC and
# EnterRoomToC; 0 is success).
NO_FREE_SLOT = 1            # creating: every numbered slot is taken
NO_SUCH_ROOM, WRONG_PASSWORD, ROOM_FULL = 1, 2, 3   # joining; full also while playing

# Item codes, T and five digits: the server acts on these.
UNLIMITED_HOLD = "T10004"   # no limit on holding pieces
NEXT_PIECES = "T10005"      # shows more of the coming pieces
PLUS_HOST = "T10003"        # plus room host: the host wins more 내공 and TP
SUPER_HOST = "T10006"       # super room host (the Super Pack's): more still
ROOM_HOSTS = ("T10014", PLUS_HOST, SUPER_HOST)  # any number of rooms a day
RATING_TIME = ("T10021", "T10022")  # 지금부터내공타임: twice the 내공 won while held
EMBLEM, TITLE = "2", "3"    # the digit after T: T2xxxx emblems, T3xxxx titles
GOLD_COIN = "T20039"        # 황금동전: an emblem that brings more TP while shown
HAMMER = "T10015"           # 해피큐브 해머: opens a Happy Cube
NICKNAME_CHANGE = "T10020"  # 닉네임 바꾸기: the player goes by another name from then on:
NICKNAME_PATTERN = "[a-zA-Z0-9가-힣]+"      # letters, digits and Hangul,
NICKNAME_BYTES = range(4, 13)               # 4 to 12 bytes (a Hangul syllable is two)
EXTRA_SLOTS = {EMBLEM: "T90002", TITLE: "T90003"}   # each one bought adds four slots
DECORATION_SLOTS, MAX_DECORATION_SLOTS = 4, 40      # without them, and at most
NO_MISSION = 0xFFFFFFFF     # an emblem or title that is for no mission
UNDER_WAY, ACCOMPLISHED = 10, 99    # a player's state in a mission
GIFT_DAYS = 365             # how long the gift box keeps a gift (the client hides older ones)
GIFT_MESSAGE = 200          # bytes of a gift's message kept

# Happy Cubes (해피큐브) go by Hangame's promotion messages: a client reports one won under
# this name, and takes the number it has as the prize of this event.
CUBE_WON, CUBES = b"HappyCubeEvent", 0xDA
