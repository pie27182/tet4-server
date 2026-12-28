"""What this server decides for itself. The client's own values are in client/."""

# Ports. The launcher knows all but the channels', which the directory tells the client.
ACCOUNTS_PORT = 10455
DIRECTORY_PORT = 15000
CHANNEL_PORT = 15001            # of the first channel. Each has two, for its lobby and its
                                # rooms: the first 15001 and 15002, the second 15003 and 15004
WEB_PORT = 8080                 # of the first channel, for browsers; the second has 8081

# Capacity.
MAX_CHANNELS = 99
MAX_PLAYERS = 2000              # in a channel: news of its lobby goes to every one of them
MAX_FRAME = 1 << 16             # bytes in a message from a client: real ones have a few hundred
MAX_BACKLOG = 1 << 20           # bytes that a client may leave unread before it is cut off
ROLL_CALL = 5                   # seconds between looks for players who are no longer here
SILENCE = 60                    # seconds without a word from a client, which is asked for one
                                # at every roll call, until it counts as gone
FAREWELL = 10                   # seconds for the players to go when the server stops

# Accounts.
ACCOUNT_NAME = r"[a-z0-9_]{3,12}"
PASSWORD_LENGTH = 8, 128
TICKET_HOURS = 12               # how long a login is good for starting the client
FAILED_LOGINS = 10              # a minute from one address
SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)

SHORTEST_GAME = 3               # seconds; one that ends sooner does not count

# TP, the points that the shop takes.
START_POINTS = 1000             # what Season 2 gave everyone
DAILY_POINTS = 2000             # what games bring in a day; after that 1 a game
WIN_TP = 6                      # the first place; each one after it brings 1 less
HOST_TP = 1                     # more for the host of a plus or super room
GOLD_COIN_TP = 5                # % more with the gold coin emblem shown
GRADE_REWARD = 50               # for each grade reached for the first time

# 내공, the rating.
PLACE_RATING = 5                # below 영웅: a game, and as much for each player placed behind
LEAVE_LOSS = 50                 # what leaving a game costs, besides the place
PLUS_HOST_BONUS = 20            # % more for the host of a plus room
SUPER_HOST_BONUS = 50           # and of a super room

DAY_STARTS = 6                  # o'clock, by the server's time
DAILY_ROOMS = 7                 # rooms a player may create without a room host item
GIFT_DAYS = 365                 # how long the gift box keeps a gift; the client hides older ones
CLUB_LEAST = 100                # TP that joining a club costs, whatever comes back for the days
                                # left of what it replaces; the client shows no less
REPORT_PAUSE = 10               # seconds between two reports of the same player
MAX_FRIENDS = 200               # the original's limit, by a text of the client
WHISPER_LENGTH = 200            # characters; the client's line has room for fewer
