"""Scripted clients through the multiplayer flow the real clients follow: lobby presence
and chat, room creation from the create dialog, joining, the game start, the in-game
relay, the end with its places, statistics, 내공 and TP, and leaving; a full room in
teams; watch mode; invitations and sending a member away."""
import unittest
from dataclasses import replace
from unittest import mock

from tet4server.config import (DAILY_POINTS, LEAVE_LOSS, PLAYER, SEND_BOARD, START_AGAIN,
                               START_POINTS, WAITING_SEATS, WATCH_ACK, WATCH_REQUEST, WATCH_RESET,
                               WATCHING, WATCHING_SEATS)
from tet4server.domain.rating import Result
from tet4server.protocol import codec
from tet4server.protocol.codec import pack
from tet4server.server import Ports, Services
from tet4server.services import game

from tests.support import Player


class Lobby(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.services = await Services(ports=Ports(0, 0, 0, 0, 0)).start()
        self.addAsyncCleanup(self.services.close)
        self.alice = Player(self, b"alice", self.services.ports)
        self.bob = Player(self, b"bob", self.services.ports)
        await self.alice.enter_channel()
        await self.bob.enter_channel()


class MultiplayerTest(Lobby):
    @mock.patch.object(game, "MIN_GAME_SECONDS", 0)
    async def test_two_players_play_a_game(self):
        alice, bob = self.alice, self.bob
        # alice sees bob arrive, his Tetris profile at layer 3 of the same batch
        added = await alice.message(alice.channel, "Channel_AddMemberToC")
        self.assertEqual(codec.unpack("Channel_AddMemberToC", added.body)["member"], b"bob")
        await bob.channel.send(pack("Channel_GetMemberListToS", game_id=b"TET4"))
        listed = await bob.until(bob.channel, "Channel_GetMemberListToC")
        self.assertEqual({m["member"] for m in listed["members"]}, {b"alice", b"bob"})

        # Lobby chat reaches everyone under the sender's id.
        await alice.channel.send(pack("Chatting_HanChatStringToS", chat=dict(
            member=b"mallory", text=dict(message=b"hello"))))
        heard = (await bob.until(bob.channel, "Chatting_HanChatStringToC"))["chat"]
        self.assertEqual((heard["member"], heard["text"]["message"]), (b"alice", b"hello"))

        # The create dialog: any slot, two players.
        created = await alice.create_room(title=b"versus", limit=2)
        self.assertEqual((created["failcode"], created["room"], created["limit"]), (0, 1, 2))
        info = (await bob.until(bob.channel, "Channel_RoomInfoToC"))["info"]
        self.assertEqual((info["room"], info["title"], info["k200e"]), (1, b"versus", b"G"))

        await alice.enter_game(1)
        seated = await alice.until(alice.game, "Room_AddMemberToC")
        self.assertEqual((seated["member"], seated["seat"], seated["host"], seated["role"]),
                         (b"alice", 0, b"alice", PLAYER))

        # bob joins from the room list and is seated next to alice in both games.
        await bob.channel.send(pack("Channel_GameJoinRoomToS", member=b"bob", room=1))
        joined = await bob.until(bob.channel, "Channel_GameJoinRoomToC")
        self.assertEqual((joined["failcode"], joined["game_port"]),
                         (0, self.services.ports.game))
        await bob.enter_game(1)
        first = await bob.until(bob.game, "Room_AddMemberToC")
        second = await bob.until(bob.game, "Room_AddMemberToC")
        self.assertEqual([(first["member"], first["seat"]), (second["member"], second["seat"])],
                         [(b"alice", 0), (b"bob", 1)])
        other = await alice.until(alice.game, "Room_AddMemberToC")
        self.assertEqual(other["member"], b"bob")

        # The host's map: its preview (name and cells) reaches the room as it came, and
        # names the place of the choice after it. A map whose name is not known is not
        # sent: an empty name would clear the board the preview showed.
        preview = pack("Room_OrderTypeMapSetTetris", name="패턴B", cells=[0x3C] * 200,
                       unknown1=1, unknown2=1)
        await alice.game.send(preview)
        await alice.game.send(pack("Room_OrderTypeMapSetTetrisToS", place=2, unknown1=1))
        await alice.game.send(pack("Room_OrderTypeMapSetTetrisToS", place=3))
        await alice.game.send(pack("Room_OrderTypeMapSetTetrisToS", place=2))
        for player in (alice, bob):
            self.assertEqual(await player.message(player.game, "Room_OrderTypeMapSetTetris"),
                             preview)
            for unknown1 in (1, 0):
                choice = await player.until(player.game, "Room_OrderTypeMapSetTetrisToC")
                self.assertEqual((choice["name"].decode("cp949"), choice["unknown1"]),
                                 ("패턴B", unknown1))

        # Only the host starts; everyone, the host included, gets LetsGameStartOk.
        start = pack("Room_OrderTypeLetsGameStartTetris", map="거북이", place=4,
                     players=[b"alice", b"bob", b"", b"", b"", b""], teams=[0] * 6)
        await bob.game.send(start)
        await alice.game.send(start)
        for player in (alice, bob):
            go = await player.until(player.game, "Room_OrderTypeLetsGameStartOkTetris")
            self.assertEqual((go["players"][:2], go["place"]), ([b"alice", b"bob"], 4))

        # The map's name is learnt from the start: the host's map choice now shows it.
        await alice.game.send(pack("Room_OrderTypeMapSetTetrisToS", place=4, unknown2=1))
        choice = await bob.until(bob.game, "Room_OrderTypeMapSetTetrisToC")
        self.assertEqual((choice["name"].decode("cp949"), choice["unknown2"]), ("거북이", 1))

        # Pieces, garbage and combos go to everyone, the sender included, unchanged.
        piece = pack("Room_OrderTypePolyMinoPutTetris", f1=7)
        garbage = pack("Room_OrderTypeGarbageSendTetris", f1=3, f2=5, f3=0x80)
        combo = pack("Room_OrderTypeComboTetris", f1=4, f2=2)
        for message in (piece, piece, garbage, combo):
            await bob.game.send(message)
        for player in (alice, bob):
            for message in (piece, piece, garbage, combo):
                name = codec.name_of(message.layer, message.id)
                self.assertEqual(await player.message(player.game, name), message)

        # alice tops out, then bob reports as the last one in, each with its statistics:
        # the game ends, bob first, with 내공 and TP by place. The report comes before the
        # board, which draws each player's progress from it.
        await alice.game.send(pack("Room_OrderTypeIWillDieTetris", seat=0, speed=12.5))
        await bob.message(bob.game, "Room_OrderTypeIWillDieTetris")
        await bob.game.send(pack("Room_OrderTypeIWillDieTetris", seat=1, lines=9, speed=43.5,
                                 max_combo=10, attack_lines=3, attack_speed=14.5))
        # bob's ten combos accomplish a mission, which bob's board will say.
        accomplished = await bob.until(bob.game, "Room_OrderTypeMissionCompleteTetrisToC")
        self.assertEqual((accomplished["mission"], accomplished["text"].decode("cp949")),
                         (1, "최다 콤보 10 이상 달성하기"))
        for player in (alice, bob):
            report = await player.message(player.game, "Room_GameReportToC")
            generic, end_of_generic = codec.MESSAGES["Room_GameReportToC"].unpack_fields(
                report.body, 4)
            self.assertEqual([(m["member"], m["wins"], m["losses"], m["rating"])
                              for m in generic["members"]],
                             [(b"bob", 1, 0, 44), (b"alice", 0, 1, 22)])
            tetris = codec.unpack("Room_OrderTypeGameReportTetrisToC",
                                  report.body[end_of_generic + 8:])   # past two empty slots
            self.assertEqual((tetris["room"], [(r["tp"], r["tp_goal"], r["rooms"])
                                               for r in tetris["reports"]]),
                             (1, [(20, DAILY_POINTS, 0), (10, DAILY_POINTS, 1)]))
            end = await player.until(player.game, "Room_OrderTypeLetsGameEndTetrisToC")
            self.assertEqual([[r[k] for k in ("member", "rank", "rating", "rating_after", "tp",
                                              "speed", "attack_lines", "attack_speed",
                                              "max_combo", "void")] for r in end["reports"]],
                             [[b"bob", 1, 0, 44, 20, 43.5, 3, 14.5, 10, 0],
                              [b"alice", 2, 0, 22, 10, 12.5, 0, 0.0, 0, 0]])
            self.assertEqual(end["reports"][0]["grade_name"].decode("cp949"), "초보")

        # TP in each player's lobby, and the new records in everyone's member list.
        change = await bob.until(bob.channel, "Shop_ChangePointInfoToC")
        self.assertEqual(change["amount"] - change["before"], 20)
        rows = {}
        while len(rows) < 3:
            message = await alice.channel.receive()
            name = codec.name_of(message.layer, message.id)
            if name == "Shop_ChangePointInfoToC":
                change = codec.unpack(name, message.body)
                rows["TP"] = change["amount"] - change["before"]
            elif name == "Channel_OrderTypeRefreshMemberToC":
                row = codec.unpack(name, message.body)
                rows[row["member"]] = (row["plays"], row["wins"], row["rating"], row["grade"])
        self.assertEqual(rows, {"TP": 10, b"bob": (1, 1, 44, 0), b"alice": (1, 0, 22, 0)})

        # bob leaves: both hear it; alice stays as the host.
        await bob.game.send(pack("Room_ExitRoomToS"))
        for player in (bob, alice):
            gone = await player.until(player.game, "Room_DeleteMemberToC")
            self.assertEqual((gone["member"], gone["host"]), (b"bob", b"alice"))
        self.assertEqual([m.member_id for m in self.services.lobby.rooms[1].members], [b"alice"])

    @mock.patch.object(game, "MIN_GAME_SECONDS", 999)
    async def test_a_game_too_short_is_void(self):
        alice, bob = self.alice, self.bob
        shop = self.services.lobby.shop
        await shop.earn(b"alice", 1000)
        self.assertTrue(await shop.buy(b"alice", "PU0HT10003D001", 1))   # 1,500 TP
        await alice.create_room(title=b"short", limit=2)
        await alice.enter_game(1)
        await bob.enter_game(1)

        await alice.game.send(pack("Room_OrderTypeLetsGameStartTetris",
                                   players=[b"alice", b"bob"], teams=[0] * 6))
        for player in (alice, bob):
            await player.until(player.game, "Room_OrderTypeLetsGameStartOkTetris")
        await alice.game.send(pack("Room_OrderTypeIWillDieTetris", seat=0))
        await bob.message(bob.game, "Room_OrderTypeIWillDieTetris")
        await bob.game.send(pack("Room_OrderTypeIWillDieTetris", seat=1))
        for player in (alice, bob):
            end = await player.until(player.game, "Room_OrderTypeLetsGameEndTetrisToC")
            self.assertEqual([(r["member"], r["tp"], r["rating_after"], r["void"])
                              for r in end["reports"]],
                             [(b"bob", 0, 0, 1), (b"alice", 0, 0, 1)])
        for member, points in ((b"alice", 500), (b"bob", START_POINTS)):
            wallet = shop.wallet(member)
            self.assertEqual((wallet.points, wallet.record.plays), (points, 0))

    @mock.patch.object(game, "MIN_GAME_SECONDS", 0)
    async def test_a_game_counts_when_the_winner_leaves_before_the_board(self):
        alice, bob = self.alice, self.bob
        await alice.create_room()
        await alice.enter_game(1)
        await bob.enter_game(1)
        shop = self.services.lobby.shop
        for member in (b"alice", b"bob"):
            await shop.finish_game(member, lambda r: Result(r, replace(r, rating=100)))
        await alice.game.send(pack("Room_OrderTypeLetsGameStartTetris",
                                   players=[b"alice", b"bob"], teams=[0] * 6))
        await bob.message(bob.game, "Room_OrderTypeLetsGameStartOkTetris")
        await alice.game.send(pack("Room_ExitRoomToS"))
        await bob.message(bob.game, "Room_DeleteMemberToC")
        await bob.game.send(pack("Room_OrderTypeIWillDieTetris", seat=1))
        await bob.game.send(pack("Room_ExitRoomToS"))
        rows = [await bob.until(bob.channel, "Channel_OrderTypeRefreshMemberToC")
                for _ in range(2)]
        # Who leaves during a game loses it, with 내공, and gets no TP.
        self.assertEqual([(r["member"], r["wins"], r["losses"], r["rating"]) for r in rows],
                         [(b"bob", 1, 0, 144), (b"alice", 0, 1, 100 - LEAVE_LOSS)])
        self.assertEqual([shop.wallet(m).points for m in (b"bob", b"alice")],
                         [START_POINTS + 20, START_POINTS])

    async def test_join_refusals(self):
        alice, bob = self.alice, self.bob
        await bob.channel.send(pack("Channel_GameJoinRoomToS", member=b"bob", room=7))
        joined = await bob.until(bob.channel, "Channel_GameJoinRoomToC")
        self.assertEqual((joined["failcode"], joined["result"]), (1, b"v2e"))   # no such room
        await alice.create_room(title=b"secret", password=b"pw", options=b"N000MNN")
        await bob.channel.send(pack("Channel_GameJoinRoomToS", member=b"bob", room=1,
                                    password=b"no"))
        joined = await bob.until(bob.channel, "Channel_GameJoinRoomToC")
        self.assertEqual(joined["failcode"], 2)                                 # wrong password


class SixPlayerTest(unittest.IsolatedAsyncioTestCase):
    @mock.patch.object(game, "MIN_GAME_SECONDS", 0)
    async def test_three_teams_of_two(self):
        services = await Services(ports=Ports(0, 0, 0, 0, 0)).start()
        self.addAsyncCleanup(services.close)
        names = [b"alice", b"bob", b"carol", b"dave", b"erin", b"frank"]
        players = [Player(self, name, services.ports) for name in names]
        for player in players:
            await player.enter_channel()
        self.assertEqual((await players[0].create_room(limit=6))["limit"], 6)
        for player in players:
            await player.enter_game(1)

        await players[0].game.send(pack("Room_OrderTypeLetsGameStartTetris", players=names,
                                        teams=[1, 2, 3, 1, 2, 3]))
        for player in players:
            go = await player.until(player.game, "Room_OrderTypeLetsGameStartOkTetris")
            self.assertEqual((go["players"], go["teams"]), (names, [1, 2, 3, 1, 2, 3]))

        # A piece reaches all six.
        piece = pack("Room_OrderTypePolyMinoPutTetris", f1=7)
        await players[1].game.send(piece)
        for player in players:
            self.assertEqual(await player.message(player.game,
                                                  "Room_OrderTypePolyMinoPutTetris"), piece)

        # They go out one after another, alice last: her team wins with dave, out second,
        # and each team shares its place, its 내공 and its TP.
        for player in (players[1], *players[3:], players[2], players[0]):
            await player.game.send(pack("Room_OrderTypeIWillDieTetris"))
            await players[0].message(players[0].game, "Room_OrderTypeIWillDieTetris"
                                     if player is not players[0] else "Room_GameReportToC")
        for player in players:
            end = await player.until(player.game, "Room_OrderTypeLetsGameEndTetrisToC")
            self.assertEqual([(r["member"], r["rank"], r["team"], r["rating_after"], r["tp"])
                              for r in end["reports"]],
                             [(b"alice", 1, 1, 110, 50), (b"dave", 1, 1, 110, 50),
                              (b"carol", 2, 3, 66, 30), (b"frank", 2, 3, 66, 30),
                              (b"erin", 3, 2, 22, 10), (b"bob", 3, 2, 22, 10)])
        self.assertEqual([services.lobby.shop.wallet(name).record.wins for name in names],
                         [1, 0, 0, 1, 0, 0])


class WatchTest(Lobby):
    NAME = "Room_OrderTypeSetSpeedLevelTetris"      # it carries the watch mode by its kind

    async def news(self, player: Player, count: int = 1) -> list[tuple[int, int, int]]:
        """The next watch mode news of a player: kind, seat or mask of seats, value."""
        news = [await player.until(player.game, self.NAME) for _ in range(count)]
        return [(n["kind"], n["seat"], n["value"]) for n in news]

    async def test_watch_mode(self):
        alice, bob, carol = players = [self.alice, self.bob,
                                       Player(self, b"carol", self.services.ports)]
        await carol.enter_channel()
        await alice.create_room(limit=3)
        for player in players:
            await player.enter_game(1)
            self.assertEqual(await self.news(player), [(WATCH_RESET, 0, 0)])
        room = self.services.lobby.rooms[1]

        async def watch(seat: int, value: int) -> None:
            await players[seat].game.send(pack(self.NAME, seat=seat, value=value, sequence=9,
                                               kind=WATCH_REQUEST))

        async def start() -> None:      # the host's client names the watchers too
            await alice.game.send(pack("Room_OrderTypeLetsGameStartTetris",
                                       players=[b"alice", b"bob", b"carol"], teams=[0] * 6))

        # carol watches: her client is told, and everyone marks her seat.
        await watch(2, 1)
        marks = [(WATCHING_SEATS, 0b100, 0), (WAITING_SEATS, 0, 0)]
        self.assertEqual(await self.news(carol, 4),
                         [(WATCH_ACK, 0, 0), (WATCHING, 0, 1), *marks])
        self.assertEqual(await self.news(alice, 2), marks)

        # The game starts without her. On its first piece alice's client is asked for the
        # board carol's client needs to draw the next ones.
        await start()
        go = await carol.until(carol.game, "Room_OrderTypeLetsGameStartOkTetris")
        self.assertEqual(go["players"], [b"alice", b"bob", b""])
        for _ in range(2):
            await alice.game.send(pack("Room_OrderTypePolyMinoPutTetris"))
            await carol.message(carol.game, "Room_OrderTypePolyMinoPutTetris")
        self.assertEqual(await self.news(alice), [(SEND_BOARD, 0, 2)])
        self.assertEqual(room.game.unseen, {b"bob"})

        # Back during the game, she waits for the next one, until it is over.
        await watch(2, 0)
        self.assertEqual(await self.news(alice, 2), [(WATCHING_SEATS, 0, 0),
                                                     (WAITING_SEATS, 0b100, 1)])
        await bob.game.send(pack("Room_OrderTypeIWillDieTetris", seat=1))
        await alice.message(alice.game, "Room_OrderTypeIWillDieTetris")
        await alice.game.send(pack("Room_OrderTypeIWillDieTetris"))
        end = await alice.until(alice.game, "Room_OrderTypeLetsGameEndTetrisToC")
        self.assertEqual([r["member"] for r in end["reports"]], [b"alice", b"bob"])
        self.assertEqual(await self.news(alice, 2), [(WATCHING_SEATS, 0, 0),
                                                     (WAITING_SEATS, 0, 0)])

        # With nobody to play against, the host may press start again.
        await watch(1, 1)
        await watch(2, 1)
        await self.news(alice, 4)
        await start()
        self.assertEqual(await self.news(alice), [(START_AGAIN, 0, 0)])
        self.assertIsNone(room.game)

        # The room's speed level goes to everyone as it came.
        level = pack(self.NAME, value=1)
        await alice.game.send(level)
        self.assertEqual(await alice.message(alice.game, self.NAME), level)


class InvitationTest(Lobby):
    async def test_invite_from_a_room(self):
        alice, bob = self.alice, self.bob
        await alice.create_room(title=b"come")
        await alice.enter_game(1)

        # The member list tells where everyone is: alice in room 1, bob in the lobby.
        await bob.channel.send(pack("Channel_GetMemberListToS", game_id=b"TET4"))
        listed = await bob.until(bob.channel, "Channel_GetMemberListToC")
        self.assertEqual({m["member"]: m["room"] for m in listed["members"]},
                         {b"alice": 1, b"bob": 0})

        await alice.channel.send(pack("Channel_InviteGameToMemberToS", member=b"alice",
                                      room=1, message=b"play?", target=b"bob"))
        invite = await bob.until(bob.channel, "Channel_InviteGameToMemberToC")
        self.assertEqual((invite["member"], invite["room"], invite["title"], invite["message"]),
                         (b"alice", 1, b"come", b"play?"))

        # bob's answer goes to alice (accepting, he then joins the room himself).
        await bob.channel.send(pack("Channel_ResponseInviteGameToS", member=b"bob",
                                    inviter=b"alice"))
        answer = await alice.until(alice.channel, "Channel_ResponseInviteGameToC")
        self.assertEqual((answer["member"], answer["k64e"]), (b"bob", 0))

        # Someone who is not in the lobby cannot be asked: the answer comes at once.
        await alice.channel.send(pack("Channel_InviteGameToMemberToS", member=b"alice",
                                      target=b"nobody"))
        answer = await alice.until(alice.channel, "Channel_ResponseInviteGameToC")
        self.assertEqual((answer["member"], answer["k64e"]), (b"nobody", 1))


class BanishTest(Lobby):
    async def test_host_sends_a_member_away(self):
        alice, bob = self.alice, self.bob
        await alice.create_room()
        await alice.enter_game(1)
        await bob.enter_game(1)

        await bob.game.send(pack("Room_ReqBanishMemberToS", member=b"alice"))   # not the host
        await alice.game.send(pack("Room_ReqBanishMemberToS", member=b"bob"))
        told = await bob.until(bob.game, "Room_ReqBanishMemberToC")
        self.assertEqual(told["member"], b"bob")
        for player in (bob, alice):
            gone = await player.until(player.game, "Room_DeleteMemberToC")
            self.assertEqual(gone["member"], b"bob")
        self.assertEqual([m.member_id for m in self.services.lobby.rooms[1].members], [b"alice"])

        # He cannot come back.
        await bob.channel.send(pack("Channel_GameJoinRoomToS", member=b"bob", room=1))
        joined = await bob.until(bob.channel, "Channel_GameJoinRoomToC")
        self.assertEqual(joined["failcode"], 1)


if __name__ == "__main__":
    unittest.main()
