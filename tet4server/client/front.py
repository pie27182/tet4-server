"""The directory of channels, the first server that a client asks. Its frames are plain."""
import logging
from typing import Callable

from ..rules.lobby import ROOMS
from ..settings import MAX_PLAYERS
from .codec import U32, Message, ProtocolError, pack
from .connection import read_frame
from .players import ports
from .views import ARENA, CHANNEL, GAME

COLUMNS = ("GameID", "SubID", "ChannelID", "ChannelIP", "ChannelPort", "ChannelName", "MaxMember",
           "MaxRoom", "MemberCnt")

log = logging.getLogger("tet4")


async def serve(host: str, channels: int, count: Callable[[], dict[int, int]], reader,
                writer) -> None:
    """`count` tells how many players are in each channel now."""
    while True:
        message = Message(None, await read_frame(reader))
        log.debug("%s <- %s", writer.get_extra_info("peername")[0], message)
        if message.name != "CDS_ReqSelect":
            raise ProtocolError(message)
        players = count()
        reply = pack("CDS_AnsSelect", transaction=message.fields().transaction, columns=COLUMNS,
                     rows=[[str(value) for value in (
                         GAME, ARENA, CHANNEL.format(number), host, ports(number)[0],
                         f"자유서버{number}", MAX_PLAYERS, ROOMS, players.get(number, 0))]
                         for number in range(1, channels + 1)])
        writer.write(U32.pack(len(reply.body)) + reply.body)
