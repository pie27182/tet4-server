"""The server as the clients meet it: accounts, the lobby, rooms, games and the shop."""
import asyncio
import json
import time
import unittest
from dataclasses import replace
from unittest import mock

from tet4server import friends
from tet4server.client import channel, game
from tet4server.client.codec import U32, Message, pack
from tet4server.client.connection import read_frame
from tet4server.client.players import FAILED
from tet4server.rules import match
from tet4server.rules.goods import GRADE_EMBLEM
from tet4server.rules.lobby import Room
from tet4server.rules.profile import Item, Record
from tet4server.settings import (ACCOUNTS_PORT, DAILY_POINTS, DAILY_ROOMS, DIRECTORY_PORT,
                                 FAILED_LOGINS, LEAVE_LOSS, START_POINTS)

from . import support
from .support import SOCKETS, TIMEOUT, Player, ServerTest, Socket


class FrontTest(ServerTest):
    async def test_the_directory(self):
        await self.player("alice")
        reader, writer = await asyncio.open_connection(self.host, DIRECTORY_PORT)
        self.addCleanup(writer.close)
        request = pack("CDS_ReqSelect", transaction=1, table="COMMON").body
        writer.write(U32.pack(len(request)) + request)
        reply = Message(None, await asyncio.wait_for(read_frame(reader), TIMEOUT)).fields()
        self.assertEqual((reply.transaction, reply.error, len(reply.columns)), (1, 0, 9))
        self.assertEqual(reply.rows, [["TET4", "0015A", "TET40015A001", self.host, "15001",
                                       "자유서버1", "2000", "100", "1"]])


class AccountTest(ServerTest):
    async def test_register_and_log_in(self):
        alice = dict(name="alice", password="correct horse")
        self.assertEqual(len((await self.account(op="register", **alice))["ticket"]), 32)
        for request, error in (
                (dict(op="register", **alice), "name taken"),
                (dict(op="register", name="Al", password="correct horse"),
                 "name: 3 to 12 of a-z, 0-9 and _"),
                (dict(op="register", name="bobby", password="short"),
                 "password: 8 to 128 characters"),
                (dict(op="login", name="alice", password="wrong"), "wrong name or password"),
                (dict(op="login", name="nobody", password="wrong"), "wrong name or password"),
                (dict(op="login", name="alice", password=5), "bad request"),
                (dict(op="quit"), "bad request"), ("quit", "bad request")):
            with self.subTest(request):
                reply = await self.account(**request) if isinstance(request, dict) else None
                self.assertEqual(reply or dict(ok=False, error=error), dict(ok=False, error=error))
        self.assertTrue((await self.account(op="login", **alice))["ok"])

    async def test_failed_logins_are_limited(self):
        for _ in range(FAILED_LOGINS):
            await self.account(op="login", name="alice", password="guess")
        reply = await self.account(op="register", name="alice", password="correct horse")
        self.assertEqual(reply["error"], "too many attempts, wait a minute")

    async def test_a_ticket_and_a_nickname(self):
        ticket = (await self.account(op="register", name="alice", password="test-pass-1"))["ticket"]
        socket = await Socket.connect(self, SOCKETS[0])
        socket.say("AuthToS", key=dict(member="alice"), ticket="A" * 32)
        self.assertEqual((await socket.hear("AuthToC")).login_result, 1)
        self.assertTrue(await socket.is_closed())

        await self.player("bobby", "Bobby")
        socket = await Socket.connect(self, SOCKETS[0])
        socket.say("AuthToS", key=dict(member="alice"), ticket=ticket)
        await socket.hear("AuthToC")
        socket.say("Channel_GetUserIdByMemberIdToS", member="alice")
        self.assertEqual((await socket.hear("Channel_GetUserIdToC")).login_result, 20005)
        socket.say("Channel_EnterChannelByUserIdToS", member="alice")       # not without one
        results = []
        for name in ("Bobby", "a-b-c", "abc", "가나다라마바사", "테트"):
            socket.say("Channel_CheckUserIdToS", member=name)
            results.append((await socket.hear("Channel_CheckUserIdToC")).result)
        self.assertEqual(results, [1, 1, 1, 1, 0])
        for name, result in (("Bobby", 1), ("테트zed", 0)):
            socket.say("Channel_MakeUserIdToS", member=name)
            self.assertEqual((await socket.hear("Channel_MakeUserIdToC")).result, result)
        socket.say("Channel_EnterChannelByUserIdToS", member="테트zed")
        self.assertEqual((await socket.hear("Channel_GetMemberInfoToC")).member, "테트zed")

    async def test_a_second_login_is_refused(self):
        alice = await self.player("alice")
        reply = await self.account(op="login", name="alice", password="test-pass-1")
        second = await Socket.connect(self, SOCKETS[0])
        second.say("AuthToS", key=dict(member="alice", game_id="TET4"), ticket=reply["ticket"])
        second.say("Channel_GetUserIdByMemberIdToS", member="alice")
        second.say("Channel_EnterChannelByUserIdToS", member="alice", game_id="TET4")
        self.assertIn("ID", (await second.hear("Channel_BanishToC")).reason)
        alice.lobby.say("Chatting_HanChatStringToS", chat=dict(text=dict(message="still here")))
        await alice.lobby.hear("Chatting_HanChatStringToC")
        third = type(alice)(self, "alice", "alice")
        alice.lobby.close()
        await third.enter_lobby(reply["ticket"])

    async def test_the_operators_notices(self):
        alice = await self.player("alice")
        write = "INSERT INTO notices (text) VALUES (?)"
        self.lobby.database.db.execute(write, ("first",))
        channel.call_the_roll(self.lobby)
        self.assertEqual((await alice.lobby.hear("Notice_NoticeToC")).text, "first")
        self.lobby.database.db.execute("DELETE FROM notices")
        self.lobby.database.db.execute(write, ("second",))
        channel.call_the_roll(self.lobby)                       # and not the first one again
        self.assertEqual((await alice.lobby.hear("Notice_NoticeToC")).text, "second")


class FriendsTest(ServerTest):
    async def line(self, player):
        """What the launcher of a player keeps open: a function that says something there and one
        that waits for the next event."""
        ticket = self.lobby.database.new_ticket(player.account)
        reader, writer = await asyncio.open_connection(self.host, ACCOUNTS_PORT)
        self.addCleanup(writer.close)

        def say(**request):
            writer.write(json.dumps(request).encode() + b"\n")

        async def hear():
            while not (line := await asyncio.wait_for(reader.readline(), TIMEOUT)).strip():
                self.assertTrue(line, "the line was closed")
            event = json.loads(line)
            return {key: event[key] for key in event if event[key] is not None and key != "id"}

        say(op="friends", name=player.account, ticket=ticket)
        self.assertTrue((await hear())["ok"])
        return say, hear

    async def test_friends(self):
        with mock.patch.object(friends, "ROLL_CALL", 0.1):
            alice, bob = await self.player("alice", gender="F"), await self.player("bobby")
            say, hear = await self.line(alice)
            bob_says, bob_hears = await self.line(bob)
            say(op="add", name="bobby")
            self.assertEqual(await hear(), dict(event="asked", name="bobby"))
            known = dict(name="alice", gender="F", rating=0, channel=1)
            self.assertEqual(await bob_hears(), dict(event="request", **known))
            bob_says(op="add", name="alice")
            self.assertEqual((await bob_hears())["event"], "no request")
            self.assertEqual(await bob_hears(), dict(event="friend", **known))
            self.assertEqual((await hear())["name"], "bobby")

            await alice.create_room(options="R000NNN")
            self.assertEqual(await bob_hears(),
                             dict(event="friend", **known, room=1, options="R000NNN"))
            alice.room.say("Room_AlterRoomToS", title="room", options="R000NNF")
            self.assertEqual((await bob_hears())["options"], "R000NNF")
            alice.room.say("Room_ExitRoomToS")
            self.assertEqual(await bob_hears(), dict(event="friend", **known))
            alice.lobby.close()
            del known["channel"]
            self.assertEqual(await bob_hears(), dict(event="friend", **known))

            say(op="add", name="bobby")
            self.assertEqual((await hear())["text"], "is your friend already")
            say(op="remove", name="bobby")
            self.assertEqual((await hear())["event"], "no friend")
            self.assertEqual(await bob_hears(), dict(event="no friend", **known))

    async def test_whispers(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        say, hear = await self.line(alice)
        for request, error in ((dict(op="whisper", name="bobby", text="hi"),
                                "cannot get whispers now"),
                               (dict(op="add", name="carol"), "is not a player"),
                               (dict(op="add", name="alice"), "is you")):
            say(**request)
            self.assertEqual(await hear(), dict(event="error", name=request["name"], text=error))
        _, bob_hears = await self.line(bob)
        say(op="whisper", name="bobby", text="안녕")
        self.assertEqual(await bob_hears(), dict(event="whisper", name="alice", text="안녕"))
        self.lobby.database.move("bobby", 0)
        say(op="whisper", name="bobby", text="are you there?")
        self.assertEqual((await hear())["text"], "is in Single Mode, where no whispers arrive")
        reply = await self.account(op="friends", name="alice", ticket="A" * 32)
        self.assertEqual(reply, dict(ok=False, error="log in again"))

    async def test_a_school(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        say, hear = await self.line(alice)
        say(op="school", name="서울고등학교", rank=7)
        say(op="add", name="nobody")
        self.assertEqual((await hear())["text"], "is not a player")
        say(op="school", name="Seoul High", rank=-1)
        self.assertEqual((await hear())["text"], "rank: 0 to 4294967295")
        alice.lobby.close()
        await alice.enter_lobby(self.lobby.database.new_ticket(alice.account))
        alice.lobby.say("Channel_OrderTypeGetDisplayMemberInfoTetrisToS", member="alice", kind=4)
        own = await alice.lobby.hear("Channel_OrderTypeGetDisplayMemberInfoTetrisToC")
        self.assertEqual((own.profile.school.name, own.profile.school.rank),
                         ("서울고등학교", 7))
        bob.lobby.say("Channel_OrderTypeGetDisplayMemberInfoTetrisToS", member="alice", kind=4)
        shown = await bob.lobby.hear("Channel_OrderTypeGetDisplayMemberInfoTetrisToC")
        self.assertEqual((shown.profile.school.name, shown.profile.school.rank),
                         ("서울고등학교", 7))

    async def test_a_guild(self):
        players = alice, bob, carol = [await self.player(name) for name in (
            "alice", "bobby", "carol")]
        for player, guild in (alice, "Night Owls"), (bob, "Night Owls!"), (carol, "올빼미단" * 5):
            say, hear = await self.line(player)
            say(op="guild", name=guild)
            say(op="add", name="nobody")
            await hear()                                        # so that is done, too
            player.lobby.close()
            await player.enter_lobby(self.lobby.database.new_ticket(player.account))
        carol.lobby.say("Channel_GetMemberListToS")
        listed = await carol.lobby.hear("Channel_GetMemberListToC")
        self.assertEqual([each.guild for each in listed.members],
                         ["Night Owls", "Night Owls", "올빼미단올빼미단올빼"])
        carol.lobby.say("Channel_OrderTypeGetDisplayMemberInfoTetrisToS", member="alice")
        basic = (await carol.lobby.hear("Channel_OrderTypeGetDisplayMemberInfoTetrisToC")).basic
        self.assertEqual((basic.gender, basic.guild), ("M", "Night Owls"))

        for text, guild in ("to us", "Night Owls"), ("to all", ""):
            alice.lobby.say("Chatting_HanChatStringToS", chat=dict(guild=guild, text=dict(
                message=text)))
        for player, *texts in (alice, "to us", "to all"), (bob, "to us", "to all"), (carol, "to all"):
            for text in texts:
                heard = (await player.lobby.hear("Chatting_HanChatStringToC")).chat
                self.assertEqual(heard.text.message, text)


class LobbyTest(ServerTest):
    async def test_refresh_a_lobby_members_record(self):
        alice, bob = [await self.player(name) for name in ("alice", "bobby")]
        self.change(bob, record=Record(wins=3, losses=5, rating=42))
        alice.lobby.say("Channel_OrderTypeRefreshMemberToS", member="bobby")
        record = await alice.lobby.hear("Channel_OrderTypeRefreshMemberToC")
        self.assertEqual((record.member, record.plays, record.wins, record.rating),
                         ("bobby", 8, 3, 42))

    async def test_players_and_chat(self):
        alice, bob = await self.player("alice", gender="F"), await self.player("bobby")
        came = await alice.lobby.hear("Channel_AddMemberToC")
        self.assertEqual((came.member, came.gender, came.grade_name), ("bobby", "M", "초보"))
        self.assertEqual((await alice.lobby.hear("Channel_OrderTypeAddMemberTetrisToC"))
                         .profile.member, "bobby")
        bob.lobby.say("Channel_GetMemberListToS")
        listed = await bob.lobby.hear("Channel_GetMemberListToC")
        self.assertEqual([(each.member, each.gender, each.room) for each in listed.members],
                         [("alice", "F", 0), ("bobby", "M", 0)])
        profiles = (await bob.lobby.hear("Channel_OrderTypeGetMemberListTetrisToC")).profiles
        self.assertEqual([each.member for each in profiles], ["alice", "bobby"])

        alice.lobby.say("Chatting_HanChatStringToS", chat=dict(
            member="mallory", text=dict(message="안녕")))
        for player in (alice, bob):
            heard = (await player.lobby.hear("Chatting_HanChatStringToC")).chat
            self.assertEqual((heard.member, heard.text.message), ("alice", "안녕"))

        bob.lobby.close()
        self.assertEqual((await alice.lobby.hear("Channel_DeleteMemberToC")).member, "bobby")

    async def test_who_is_no_longer_here(self):
        with mock.patch.object(channel, "SILENCE", 0.4):
            alice, bob = [await self.player(name) for name in ("alice", "bobby")]
            for _ in range(5):                                  # and bob has hung up
                channel.call_the_roll(self.lobby)
                await alice.lobby.hear("Channel_DetectGhostToC")
                alice.lobby.say("Channel_DetectGhostToS", value=59)
                await asyncio.sleep(0.15)
        self.assertEqual(list(self.lobby.players), ["alice"])
        self.assertTrue(await bob.lobby.is_closed())
        self.assertEqual(self.lobby.database.counts(), {1: 1})

    async def test_the_lobby_opens(self):
        alice = await self.player("alice")
        alice.lobby.say("Item_GetItemStateToS", member="alice")
        await alice.lobby.hear("Item_GetItemStateToC")
        goods = await alice.lobby.hear("Shop_GetShopInfoToC")       # a second later
        self.assertEqual([board.code for board in goods.boards], ["BDT001", "BDT002", "BDT003"])

    async def test_a_report_is_kept_for_the_operators(self):
        alice = await self.player("alice")
        for reason in ("abuse", "again"):           # two in ten seconds: only the first
            alice.lobby.say("Channel_ComplaintSvcKorToS", reported="bobby", reason=reason,
                            chat=[dict(member="bobby", time="12:00", text="욕")])
        alice.lobby.say("Channel_GetRoomListToS")
        await alice.lobby.hear("Channel_GetRoomListToC")
        kept, = self.lobby.database.db.execute("SELECT * FROM reports").fetchall()
        self.assertEqual(kept[1:5], (1, "alice", "bobby", "abuse"))
        self.assertIn("12:00", kept[5])

    async def test_a_broken_message_hurts_nobody_else(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        with self.assertLogs("tet4", "ERROR"):
            alice.lobby.send(Message(0, pack("Channel_GameJoinRoomToS", member="x").body[:-6]))
            alice.lobby.say("Channel_GetRoomListToS")
            await alice.lobby.hear("Channel_GetRoomListToC")
        alice.lobby.writer.write(b"garbage" * 10)
        self.assertTrue(await alice.lobby.is_closed())
        self.assertEqual((await bob.lobby.hear("Channel_DeleteMemberToC")).member, "alice")


class RoomTest(ServerTest):
    async def test_create_join_and_leave(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        await alice.create_room("versus", password="pw")
        info = (await bob.lobby.hear("Channel_RoomInfoToC")).info
        self.assertEqual((info.room, info.title, info.private, info.creator, info.limit),
                         (1, "versus", 1, "alice", 2))
        seat = await alice.room.hear("Room_AddMemberToC")
        self.assertEqual((seat.member, seat.seat, seat.host, seat.role),
                         ("alice", 0, "alice", "v4e"))

        for room, password, error in ((7, "", ""), (1, "no", "비밀번호가 틀렸습니다.")):
            bob.lobby.say("Channel_GameJoinRoomToS", room=room, password=password)
            refused = await bob.lobby.hear("Channel_GameJoinRoomToC")
            self.assertEqual((refused.result, refused.error), (FAILED, error))
        await bob.join_room(1, "pw")
        self.assertEqual([(await bob.room.hear("Room_AddMemberToC")).member for _ in range(2)],
                         ["alice", "bobby"])
        self.assertEqual((await alice.room.hear("Room_AddMemberToC")).member, "bobby")
        bob.lobby.say("Channel_GetRoomListToS")
        listed = await bob.lobby.hear("Channel_GetRoomListToC")
        self.assertEqual((listed.room_count, [(each.room, each.state) for each in listed.rooms]),
                         (100, [(1, 5)]))                                   # it is full
        self.assertEqual([(each.member, each.seat) for each in listed.rooms[0].players],
                         [("alice", 0), ("bobby", 1)])

        carol = await self.player("carol")
        carol.lobby.say("Channel_GameJoinRoomToS", room=1, password="pw")
        self.assertEqual((await carol.lobby.hear("Channel_GameJoinRoomToC")).result, FAILED)

        alice.room.say("Chatting_ChatStringToS", role="v4e", member="alice", k41e="hello")
        self.assertEqual((await bob.room.hear("Chatting_ChatStringToC")).k41e, "hello")
        alice.room.say("Room_AlterRoomToS", title="other", options="N000MNN00000")
        changed = (await bob.room.hear("Room_GetRoomInfoToC")).info
        self.assertEqual((changed.title, changed.options), ("other", "N000MNN00000"))

        alice.room.say("Room_ExitRoomToS")                      # bob is the host then
        for player in (alice, bob):
            gone = await player.room.hear("Room_DeleteMemberToC")
            self.assertEqual((gone.member, gone.host), ("alice", "bobby"))
        bob.room.close()
        while (await carol.lobby.hear("Channel_RoomInfoToC")).info.state:
            pass                                                # until the room is gone
        self.assertEqual(self.lobby.rooms, {})

    async def test_nobody_gets_in_by_the_game_socket_alone(self):
        alice, _ = await self.player("alice"), await self.player("bobby")
        await alice.create_room()
        for name in ("bobby", "nobody", "alice"):
            socket = await Socket.connect(self, SOCKETS[1])
            socket.say("Room_EnterRoomToS", room=1, member=name)
            self.assertEqual((await socket.hear("Room_EnterRoomToC")).result, FAILED)
            self.assertTrue(await socket.is_closed())

    async def test_an_older_connections_message_before_the_shares(self):
        alice = await self.player("alice")
        reader, writer = await asyncio.open_connection(self.host, SOCKETS[1])
        body = b"XLBP" + pack("Room_EnterRoomToS", room=1, member="alice").body
        writer.write(U32.pack(len(body)) + body + b"\1" * 48)
        self.assertEqual(len(await asyncio.wait_for(reader.readexactly(48), TIMEOUT)), 48)
        writer.close()
        self.assertEqual(alice.name, "alice")

    async def test_rooms_a_day(self):
        alice = await self.player("alice")
        for _ in range(DAILY_ROOMS):
            await alice.create_room()
            alice.room.say("Room_ExitRoomToS")
            await alice.room.hear("Room_DeleteMemberToC")
        alice.lobby.say("Channel_AutoEnterRoomToS", room=0xFFFFFFFF, title="one more",
                        options="Y000MNN", limit=2)
        self.assertEqual((await alice.lobby.hear("Channel_CreateRoomToC")).result, "v2e")
        self.change(alice, items={"T10014": Item(end=9e9)})
        await alice.create_room()                               # with a room host item

    async def test_a_room_that_its_creator_never_enters(self):
        alice = await self.player("alice")
        for name, number in (("Channel_AutoEnterRoomToS", 0xFFFFFFFF),
                             ("Channel_CreateRoomToS", 5)):     # in a place of its choice
            alice.lobby.say(name, room=number, title="gone", options="Y000MNN", limit=2)
            created = await alice.lobby.hear("Channel_CreateRoomToC")
        self.assertEqual((created.room, list(self.lobby.rooms)), (5, [5]))
        alice.lobby.close()
        bob = await self.player("bobby")
        bob.lobby.say("Channel_GetRoomListToS")
        self.assertEqual((await bob.lobby.hear("Channel_GetRoomListToC")).rooms, [])

    async def test_two_in_the_same_free_place(self):
        alice, bob, carol = [await self.player(name) for name in ("alice", "bobby", "carol")]
        for player, options, password, room in (
                (alice, "Y000MNN", "", 5), (bob, "R000MNN", "", 5),     # one room for both
                (carol, "Y000MNN", "pw", 1)):                           # not for this one
            player.lobby.say("Channel_CreateRoomToS", room=5, title=player.name, limit=3,
                             options=options, password=password)
            created = await player.lobby.hear("Channel_CreateRoomToC")
            self.assertEqual(created.room, room)
        for player in (bob, alice):                             # the faster one is the host
            player.room = await Socket.connect(self, SOCKETS[1])
            player.room.say("Room_EnterRoomToS", room=5, member=player.name)
            self.assertEqual((await player.room.hear("Room_AddMemberToC")).host, "bobby")
        self.assertEqual(self.lobby.rooms[5].title, "alice")
        carol.lobby.say("Channel_GameJoinRoomToS", room=5)
        entrance = await carol.lobby.hear("Channel_GameJoinRoomToC")
        for player in (bob, alice):
            player.room.say("Room_ExitRoomToS")
            await player.room.hear("Room_DeleteMemberToC")
        await carol.enter_room(entrance)                        # has closed, and opens again
        self.assertEqual(self.lobby.rooms[5].host.name, "carol")

    async def test_a_room_for_friends(self):
        alice, bob, carol = [await self.player(name) for name in ("alice", "bobby", "carol")]
        self.lobby.database.befriend("alice", "bobby")
        self.lobby.database.befriend("bobby", "alice")
        await alice.create_room(options="Y000MNF")
        for player, letters in ((bob, "FN"), (carol, "F")):     # the client keeps the last one
            player.lobby.say("Channel_GetRoomListToS")
            await player.lobby.hear("Channel_GetRoomListToC")
            for letter in letters:
                info = (await player.lobby.hear("Channel_RoomInfoToC")).info
                self.assertEqual(info.options[6], letter)
        await bob.join_room(1)

    async def test_invitations(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        await alice.create_room("come", password="1234")
        alice.lobby.say("Channel_InviteGameToMemberToS", target="bobby", message="play?")
        asked = await bob.lobby.hear("Channel_InviteGameToMemberToC")
        self.assertEqual((asked.member, asked.room, asked.message, asked.password),
                         ("alice", 1, "play?", "1234"))
        bob.lobby.say("Channel_ResponseInviteGameToS", member="bobby", inviter="alice")
        alice.lobby.say("Channel_InviteGameToMemberToS", target="nobody")
        for name, answer in (("bobby", 0), ("nobody", 1)):
            reply = await alice.lobby.hear("Channel_ResponseInviteGameToC")
            self.assertEqual((reply.member, reply.answer), (name, answer))

    async def test_the_host_sends_a_member_away(self):
        alice, bob = await self.in_room("alice", "bobby")
        bob.room.say("Room_ReqBanishMemberToS", member="alice")         # not the host
        alice.room.say("Room_ReqBanishMemberToS", member="bobby")
        self.assertEqual((await bob.room.hear("Room_ReqBanishMemberToC")).member, "bobby")
        for player in (alice, bob):
            self.assertEqual((await player.room.hear("Room_DeleteMemberToC")).member, "bobby")
        bob.lobby.say("Channel_GameJoinRoomToS", room=1)                # and keeps it out
        self.assertEqual((await bob.lobby.hear("Channel_GameJoinRoomToC")).result, FAILED)

    async def test_a_map(self):
        alice, bob = await self.in_room("alice", "bobby")
        bob.room.say("Room_OrderTypeMapSetTetrisToS", place=5)          # not the host
        for place, random in ((4, 0), (0, 1)):
            alice.room.say("Room_OrderTypeMapSetTetrisToS", place=place, random=random)
        chosen = [await bob.room.hear("Room_OrderTypeMapSetTetrisToC") for _ in range(2)]
        self.assertEqual([(each.name, each.random) for each in chosen], [("거북이", 0), ("노맵", 1)])
        while (await bob.lobby.hear("Channel_RoomInfoToC")).info.options != "Y000MNN00400":
            pass                                                # the lobby is told as well


class SingleModeTest(ServerTest):
    async def test_only_its_client_waits_for_the_share(self):
        """Any other one may crash while it does."""
        alice, bob = await self.player("alice"), await self.player("bobby")
        with mock.patch.object(game, "SHARE_DELAY", 60):
            await alice.create_room()
            await bob.join_room(1)
            bob.room.say("Room_ExitRoomToS")
            await bob.room.hear("Room_DeleteMemberToC")
            self.lobby.players["bobby"].admitted = Room(0, self.lobby.players["bobby"], "", "", "", 1)
            with self.assertRaises(asyncio.TimeoutError), mock.patch.object(support, "TIMEOUT", 0.3):
                await Socket.connect(self, SOCKETS[1])

    async def test_a_game(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        alice.lobby.say("Room_OrderTypeAutoEnterSingleModeRoomTetrisToS", member="alice",
                        options="N000S", game_id="TET4", sub_id="0015A")
        reply = await alice.lobby.hear("Room_OrderTypeAutoEnterSingleModeRoomTetrisToC")
        self.assertEqual((reply.member, reply.options, reply.game_host, reply.game_port),
                         ("", "N000S", self.host, SOCKETS[1]))
        alice.lobby.say("Channel_CreateRoomToS", title="alone")
        created = await alice.lobby.hear("Channel_CreateRoomToC")
        self.assertEqual((created.room, created.options, created.limit), (0, "N000S", 1))
        await alice.enter_room(created)
        bob.lobby.say("Channel_GetRoomListToS")
        listed = await bob.lobby.hear("Channel_GetRoomListToC")
        self.assertEqual(listed.rooms, [])                                  # nobody's business

        self.change(alice, items={"T10004": Item(end=9e9)}, school="서울고등학교", school_rank=7)
        alice.room.say("Room_AlterRoomToS")
        alice.room.say("Room_StartNewGameToS", k59e="v6e")
        items, = (await alice.room.hear("Room_OrderTypeStartNewGameTetrisToC")).items
        self.assertEqual((items.member, items.hold, items.next), ("alice", 1, 0))
        for value, completed, expected in ((9000, 1, (9000, 1, [9000, 0, 0, 0, 0])),
                                           (5000, 0, (0, 2, [9000, 0, 0, 0, 0])),
                                           (7000, 1, (7000, 3, [7000, 9000, 0, 0, 0]))):
            alice.room.say("Room_OrderTypeSingleModeGameReportTetrisToS", member="alice", mode=1,
                           value=value, completed=completed)
            reply = await alice.room.hear("Room_OrderTypeSingleModeGameReportTetrisToC")
            records = reply.records
            self.assertEqual((records.result, records.plays, records.values), expected)
            self.assertEqual((records.mode, records.rank, records.ranked), (1, 1, 1))
            self.assertEqual((reply.day.school.name, reply.day.school.rank),
                             ("서울고등학교", 7))
        self.assertRegex(records.dates[0], r"^\d{4}\.\d\d\.\d\d$")
        alice.room.say("Room_ExitRoomToS")
        await alice.room.hear("Room_DeleteMemberToC")


@mock.patch.object(match, "SHORTEST_GAME", 0)
class GameTest(ServerTest):
    async def test_desktop_launcher_host_starts_shared_round_with_legacy_packet(self):
        alice = Player(self, "alice", "alice")
        login = await self.account(op="register", name="alice", password="test-pass-1",
                                   launcher="tet4-bag-v1")
        await alice.enter_lobby(login["ticket"])
        bob, carol = [await self.player(name) for name in ("bobby", "carol")]
        bob.room_capability = "tet4-bag-v1"
        room = await alice.create_room(options="N000MNN", limit=3)
        await bob.join_room(room)
        await carol.join_room(room)
        speed = "Room_OrderTypeSetSpeedLevelTetris"
        carol.room.say(speed, seat=2, value=1, sequence=9, kind=8)
        for _ in range(5):  # room entry settings plus four responses to watch mode
            await carol.room.hear(speed)
        with mock.patch.object(game, "randbits", return_value=0):
            alice.room.say("Room_OrderTypeLetsGameStartTetris", map="노맵",
                           players=["alice", "bobby", "carol", "", "", ""], teams=[0] * 6)
            for each in (alice, bob, carol):
                reply = await each.room.hear("Room_OrderTypeLetsGameStartOkTetris")
                self.assertEqual(bytes(reply.cells), b"T4Q!" + bytes(4) if each != carol else b"")

    async def test_shared_piece_seed_is_once_per_round_and_requires_every_player(self):
        alice, bob = [await self.player(name) for name in ("alice", "bobby")]
        alice.room_capability = bob.room_capability = "tet4-bag-v1"
        await alice.create_room(options="N000MNN")
        await bob.join_room(1)
        proposal = 0x1234ABCD
        args = dict(players=["alice", "bobby"] + [""] * 4, teams=[0] * 6,
                    map="노맵", cells=list(b"T4Q?" + proposal.to_bytes(4, "little")))
        with mock.patch.object(game, "randbits", return_value=0xABC12345) as random_seed:
            bob.room.say("Room_OrderTypeLetsGameStartTetris", **args)
            alice.room.say("Room_OrderTypeLetsGameStartTetris", **args)
            alice.room.say("Room_OrderTypeLetsGameStartTetris", **args)
            for each in (alice, bob):
                reply = await each.room.hear("Room_OrderTypeLetsGameStartOkTetris")
                self.assertEqual(bytes(reply.cells), b"T4Q!\x88\x88\xf5\xb9")
            random_seed.assert_called_once_with(32)
        await bob.die()
        await alice.die()
        await alice.room.hear("Room_OrderTypeLetsGameEndTetrisToC")
        bob.room.say("Room_ExitRoomToS")
        await alice.room.hear("Room_DeleteMemberToC")
        bob.room_capability = ""
        await bob.join_room(1)
        with mock.patch.object(game, "randbits") as random_seed:
            alice.room.say("Room_OrderTypeLetsGameStartTetris", **args)
            for each in (alice, bob):
                reply = await each.room.hear("Room_OrderTypeLetsGameStartOkTetris")
                self.assertEqual(reply.cells, [])
            random_seed.assert_not_called()

    async def start(self, players: list, teams: list[int] = [0] * 6) -> None:
        names = [player.name for player in players] + [""] * (6 - len(players))
        players[0].room.say("Room_OrderTypeLetsGameStartTetris", map="거북이", place=4,
                            players=names, teams=teams)
        for player in players:
            started = await player.room.hear("Room_OrderTypeLetsGameStartOkTetris")
            self.assertEqual((started.map, started.place, started.players, started.teams),
                             ("거북이", 4, names, teams))
            items = (await player.room.hear("Room_OrderTypeStartNewGameTetrisToC")).items
            self.assertEqual([item.member for item in items], [each.name for each in players])

    async def test_a_game_of_two(self):
        alice, bob = players = await self.in_room("alice", "bobby")
        self.change(alice, school="서울고등학교", school_rank=7)
        self.change(bob, school="부산고등학교", school_rank=2)
        bob.room.say("Room_OrderTypeLetsGameStartTetris", players=["alice", "bobby"] + [""] * 4,
                     teams=[0] * 6)                             # not the host: nothing happens
        await self.start(players)
        for player in players:                                  # the sender hears itself
            bob.room.say("Room_OrderTypeComboTetris", seat=1)
            self.assertEqual((await player.room.hear("Room_OrderTypeComboTetris")).seat, 1)

        await alice.die(speed=12.5)
        await bob.die(lines=9, speed=43.5, max_combo=10, attack_lines=3, attack_speed=14.5)
        done = await bob.room.hear("Room_OrderTypeMissionCompleteTetrisToC")
        self.assertEqual((done.mission, done.text), (1, "최다 콤보 10 이상 달성하기"))
        for player in players:
            records = (await player.room.hear("Room_GameReportToC")).members
            self.assertEqual([(each.member, each.wins, each.losses, each.rating)
                              for each in records], [("alice", 0, 1, 5), ("bobby", 1, 0, 10)])
            days = await player.room.hear("Room_OrderTypeGameReportTetrisToC")
            self.assertEqual((days.room, [(each.tp, each.tp_goal, each.rooms)
                                          for each in days.reports]),
                             (1, [(5, DAILY_POINTS, 1), (6, DAILY_POINTS, 0)]))
            self.assertEqual([(each.school.name, each.school.rank)
                              for each in days.reports],
                             [("서울고등학교", 7), ("부산고등학교", 2)])
            rows = (await player.room.hear("Room_OrderTypeLetsGameEndTetrisToC")).reports
            self.assertEqual(
                [(row.member, row.rank, row.rating, row.rating_after, row.tp, row.speed,
                  row.attack_lines, row.attack_speed, row.max_combo, row.void) for row in rows],
                [("bobby", 1, 0, 10, 6, 43.5, 3, 14.5, 10, 0),
                 ("alice", 2, 0, 5, 5, 12.5, 0, 0, 0, 0)])
        self.assertEqual((await bob.lobby.hear("Shop_ChangePointInfoToC")).amount,
                         START_POINTS + 6)
        news = [await alice.lobby.hear("Channel_OrderTypeRefreshMemberToC") for _ in range(2)]
        self.assertEqual({each.member: (each.plays, each.wins, each.rating) for each in news},
                         {"alice": (1, 0, 5), "bobby": (1, 1, 10)})

    async def test_a_player_out_early_sees_its_rating(self):
        alice, bob, carol = players = await self.in_room("alice", "bobby", "carol")
        self.change(carol, school="서울고등학교", school_rank=7)
        await self.start(players)
        await carol.die()
        report = await carol.room.hear("Room_OrderTypeMiniGameReportTetrisToC")
        self.assertEqual((report.member, report.room, report.rating, report.day.tp),
                         ("carol", 1, 5, 4))
        self.assertEqual((report.day.school.name, report.day.school.rank),
                         ("서울고등학교", 7))
        carol.room.say("Room_ExitRoomToS")                      # she need not wait for the end
        self.assertEqual((await carol.lobby.hear("Shop_ChangePointInfoToC")).amount,
                         START_POINTS + 4)
        self.assertEqual((await carol.lobby.hear("Channel_OrderTypeRefreshMemberToC")).rating, 5)
        alice.room.say("Room_ExitRoomToS")                      # this one leaves the game
        self.assertEqual((await alice.lobby.hear("Channel_OrderTypeRefreshMemberToC")).losses, 1)
        await bob.die()
        rows = (await bob.room.hear("Room_OrderTypeLetsGameEndTetrisToC")).reports
        self.assertEqual([(row.member, row.rank, row.left, row.tp, row.rating_after)
                          for row in rows],
                         [("bobby", 1, 0, 6, 15), ("alice", 2, 1, 0, 0), ("carol", 3, 0, 4, 5)])
        self.assertEqual(self.lobby.players["alice"].profile.record.rating, 0)

    async def test_leaving_costs(self):
        alice, bob = players = await self.in_room("alice", "bobby")
        for player in players:
            self.change(player, record=Record(rating=100))
        await self.start(players)
        alice.room.say("Room_ExitRoomToS")
        await bob.room.hear("Room_DeleteMemberToC")
        await bob.die()
        records = [self.lobby.players[name].profile.record for name in ("alice", "bobby")]
        self.assertEqual([(each.wins, each.losses, each.rating) for each in records],
                         [(0, 1, 100 - LEAVE_LOSS), (1, 0, 110)])

    async def test_players_may_join_a_room_while_a_game_is_going(self):
        alice, bob = players = await self.in_room("alice", "bobby")
        await self.start(players)
        piece = "Room_OrderTypePolyMinoPutTetris"
        alice.room.say(piece)
        await alice.room.hear(piece)
        carol = await self.player("carol")
        carol.lobby.say("Channel_GetRoomListToS")
        listed = await carol.lobby.hear("Channel_GetRoomListToC")
        self.assertEqual((listed.rooms[0].state, listed.rooms[0].playing), (4, 1))
        await carol.join_room(1)
        speed = "Room_OrderTypeSetSpeedLevelTetris"
        first = await carol.room.hear(speed)
        self.assertEqual((first.kind, first.seat, first.value), (7, 0, 0))
        self.assertEqual([(await carol.room.hear("Room_AddMemberToC")).member
                          for _ in range(3)], ["alice", "bobby", "carol"])
        self.assertEqual((await alice.room.hear("Room_AddMemberToC")).member, "carol")
        seen = [(each.kind, each.seat, each.value)
                for each in [await carol.room.hear(speed) for _ in range(2)]]
        self.assertEqual(seen, [(6, 0, 0), (4, 4, 1)])
        self.assertEqual((await carol.lobby.hear("Channel_RoomInfoToC")).info.playing, 1)
        watching, waiting, board = [await alice.room.hear(speed) for _ in range(3)]
        self.assertEqual((watching.kind, waiting.kind), (6, 4))
        self.assertEqual((board.kind, board.seat, board.value), (3, 0, 2))
        await bob.room.hear("Room_AddMemberToC")
        for _ in range(2):
            await bob.room.hear(speed)
        bob.room.say(piece, seat=1)
        await bob.room.hear(piece)
        board = await bob.room.hear(speed)
        self.assertEqual((board.kind, board.seat, board.value), (3, 1, 2))

    async def test_team_start_follows_desktop_combinations(self):
        alice, bob, carol = players = await self.in_room("alice", "bobby", "carol")
        speed = "Room_OrderTypeSetSpeedLevelTetris"
        await alice.room.hear(speed)  # new room
        names = [player.name for player in players] + [""] * 3
        for choices in ([1, 1, 0], [1, 1, 1], [1, 2, 4]):
            alice.room.say("Room_OrderTypeLetsGameStartTetris", players=names,
                           teams=[*choices, 0, 0, 0])
            self.assertEqual((await alice.room.hear(speed)).kind, 5)
        await self.start(players, [1, 2, 0, 0, 0, 0])

    async def test_a_short_game_is_void(self):
        with mock.patch.object(match, "SHORTEST_GAME", 999):
            alice, bob = players = await self.in_room("alice", "bobby")
            await self.start(players)
            for player in players:
                await player.die()
            for player in players:
                judged = await player.room.hear("Room_OrderTypeGameInfoToC")
                self.assertEqual((judged.judged, judged.counts), (1, 0))
                rows = (await player.room.hear("Room_OrderTypeLetsGameEndTetrisToC")).reports
                self.assertEqual([(row.member, row.void, row.tp, row.rating_after)
                                  for row in rows], [("bobby", 1, 0, 0), ("alice", 1, 0, 0)])
        self.assertEqual(self.lobby.players["bobby"].profile.record, Record())

    async def test_three_teams_of_two(self):
        names = ["alice", "bobby", "carol", "dave", "erin", "frank"]
        players = await self.in_room(*names)
        await self.start(players, [1, 2, 3, 1, 2, 3])
        for player in (players[1], *players[3:], players[2], players[0]):
            await player.die(lines=2)
        for player in players:
            rows = (await player.room.hear("Room_OrderTypeLetsGameEndTetrisToC")).reports
            self.assertEqual([(row.member, row.rank, row.team, row.rating_after, row.tp)
                              for row in rows],
                             [("alice", 1, 1, 25, 6), ("dave", 1, 1, 25, 6),
                              ("carol", 2, 3, 15, 5), ("frank", 2, 3, 15, 5),
                              ("erin", 3, 2, 5, 4), ("bobby", 3, 2, 5, 4)])

    async def test_a_happy_cube(self):
        alice, bob = players = await self.in_room("alice", "bobby")
        await self.start(players)
        for _ in range(2):                                      # one a game
            alice.room.say("Room_GaeaGameValueSvcKorToS", values=[dict(name="HappyCubeEvent")])
        won = await alice.lobby.hear("Channel_GaeaPrizeDataSvcKorToC")
        self.assertEqual((won.event, won.value), (0xDA, 1))
        await alice.die()
        self.assertEqual(self.lobby.players["alice"].profile.cubes, 1)

    async def test_the_watch_mode(self):
        alice, bob, carol = players = await self.in_room("alice", "bobby", "carol")
        name = "Room_OrderTypeSetSpeedLevelTetris"

        async def news(player, count: int) -> list[tuple[int, int, int]]:
            heard = [await player.room.hear(name) for _ in range(count)]
            return [(each.kind, each.seat, each.value) for each in heard]

        for player in players:
            self.assertEqual(await news(player, 1), [(7, 0, 0)])
        carol.room.say(name, seat=2, value=1, sequence=9, kind=8)
        self.assertEqual(await news(carol, 4), [(9, 0, 0), (2, 0, 1), (6, 4, 0), (4, 0, 0)])
        self.assertEqual(await news(alice, 2), [(6, 4, 0), (4, 0, 0)])

        # The game goes on without her, and she sees a field from its first piece on.
        await_start = dict(players=["alice", "bobby", "carol", "", "", ""], teams=[0] * 6)
        alice.room.say("Room_OrderTypeLetsGameStartTetris", **await_start)
        started = await carol.room.hear("Room_OrderTypeLetsGameStartOkTetris")
        self.assertEqual(started.players, ["alice", "bobby", "", "", "", ""])
        for _ in range(2):
            alice.room.say("Room_OrderTypePolyMinoPutTetris")
            await carol.room.hear("Room_OrderTypePolyMinoPutTetris")
        game = self.lobby.database.game("carol")
        self.assertEqual((game["viewers"], game["playing"]), (["carol"], {"alice": 0, "bobby": 1}))
        self.assertEqual([player["name"] for player in game["shown"]["players"]], ["alice", "bobby"])
        self.assertEqual(await news(alice, 1), [(3, 0, 2)])
        carol.room.say(name, seat=2, value=0, sequence=10, kind=8)
        self.assertEqual(await news(alice, 2), [(6, 0, 0), (4, 4, 1)])      # she waits
        await bob.die()
        await bob.room.hear("Room_OrderTypeMiniGameReportTetrisToC")
        game = self.lobby.database.game("carol")
        self.assertEqual((game["playing"], game["shown"]["players"][1]["out"]), ({"alice": 0}, True))
        await alice.die()
        rows = (await carol.room.hear("Room_OrderTypeLetsGameEndTetrisToC")).reports
        self.assertIsNone(self.lobby.database.game("carol"))
        self.assertEqual([row.member for row in rows], ["alice", "bobby"])
        self.assertEqual(await news(alice, 2), [(6, 0, 0), (4, 0, 0)])

        # With nobody to play against, the host may press start again.
        for player in (bob, carol):
            player.room.say(name, value=1, sequence=11, kind=8)
        await news(alice, 4)
        alice.room.say("Room_OrderTypeLetsGameStartTetris", **await_start)
        state = await alice.room.hear("Room_OrderTypeRoomInfoTetris")
        self.assertEqual((state.seat, state._1), (0, 0))        # or her client takes it for started
        self.assertEqual(await news(alice, 1), [(5, 0, 0)])
        alice.room.say(name, seat=0, value=3)                   # a speed level is for everyone
        self.assertEqual(await news(alice, 1), [(0, 0, 3)])


class ShopTest(ServerTest):
    async def buy(self, player, code: str, quantity: int = 1, **gift):
        player.lobby.say("Shop_ReqBuyProductToS", code=code, quantity=quantity, **gift)
        return (await player.lobby.hear("Shop_ResBuyProductToC")).result

    async def test_buying(self):
        alice = await self.player("alice")
        alice.lobby.say("Shop_GetShopInfoToS")
        goods = await alice.lobby.hear("Shop_GetShopInfoToC")
        prices = {product.code: product.price for product in goods.products}
        self.assertEqual({code for group in goods.groups for code in group.products}, set(prices))
        self.assertEqual(await self.buy(alice, "PF0HT10004D007"), 0)
        self.assertEqual((await alice.lobby.hear("Shop_ChangePointInfoToC")).amount,
                         START_POINTS - prices["PF0HT10004D007"])
        inventory = await alice.lobby.hear("Shop_GetInventoryInfoToC")
        self.assertEqual([(item.code, item.kind, len(item.end)) for item in inventory.items.items],
                         [("T10004", "T", 14)])
        day = await alice.lobby.hear("Channel_OrderTypeDayCntInfoTetrisToC")
        self.assertEqual((day.hold, day.plus, day.rooms_allowed, day.tp_goal),
                         (1, 0, DAILY_ROOMS, DAILY_POINTS))
        for code, quantity in (("PP0HT10006D030", 1), ("no such", 1), ("PF0HT10005D003", 99)):
            self.assertEqual(await self.buy(alice, code, quantity), 1)
        alice.lobby.say("Shop_GetPointInfoToS", kind="TP")
        self.assertEqual((await alice.lobby.hear("Shop_GetPointInfoToC")).amount,
                         START_POINTS - prices["PF0HT10004D007"])

    async def test_what_runs_out_and_a_new_day(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        self.change(alice, items={code: Item(end=time.time() + 9) for code in ("T10004", "T20062")},
                    emblem="T20062", rooms=DAILY_ROOMS, earned=5)
        with mock.patch.object(time, "time", lambda now=time.time(): now + 86400):
            channel.call_the_roll(self.lobby)
        self.assertEqual((await alice.lobby.hear("Shop_GetInventoryInfoToC")).items.items, [])
        day = await alice.lobby.hear("Channel_OrderTypeDayCntInfoTetrisToC")
        self.assertEqual((day.hold, day.rooms, day.tp), (0, 0, 0))
        change = await bob.lobby.hear("Channel_OrderTypeChangeDisplayMemberInfoToC")
        self.assertEqual((change.member, change.emblem), ("alice", GRADE_EMBLEM))

    async def test_a_club(self):
        alice = await self.player("alice")
        self.change(alice, points=6000, items={"T10003": Item(end=time.time() + 15 * 86400)})
        alice.lobby.say("Shop_RequestCanPurchaseToS", code="PM0HT10002D030")
        refund, = (await alice.lobby.hear("Shop_ResponseCanPurchaseToC")).refunds
        self.assertEqual(refund.code, "PU0HT10003D030")
        self.assertAlmostEqual(refund.amount, 3500, delta=1)
        self.assertEqual(await self.buy(alice, "PM0HT10002D030"), 0)
        inventory = await alice.lobby.hear("Shop_GetInventoryInfoToC")
        club, (payment,) = inventory.membership.club, inventory.membership.payments
        self.assertEqual((inventory.items.items, club, club.name, club.price),
                         ([], payment, "자유Club", 5500))
        self.assertAlmostEqual(club.discount, 3500, delta=1)
        self.assertEqual(inventory.membership.next_payment, club.end)
        self.assertEqual((await alice.lobby.hear("Channel_OrderTypeDayCntInfoTetrisToC")).plus, 1)
        for renew, state in (b"NR", b"YY", b"NR"):              # leave; stay after all; leave
            alice.lobby.say("Shop_RequestReserveSurrenderToS", id=club.id, renew=renew)
            reply = await alice.lobby.hear("Shop_ResponseReserveSurrenderToC")
            self.assertEqual((reply.id, reply.renew, reply.result), (club.id, renew, 0))
            inventory = await alice.lobby.hear("Shop_GetInventoryInfoToC")
            self.assertEqual(inventory.membership.club.state, state)
        alice.lobby.say("Shop_RequestChangeLiqidMethodToS", id=club.id)     # only TP will do
        self.assertEqual((await alice.lobby.hear("Shop_ResponseChangeLiqidMethodToC")).result, 1)
        with mock.patch.object(time, "time", lambda now=time.time(): now + 30 * 86400):
            channel.call_the_roll(self.lobby)
        inventory = await alice.lobby.hear("Shop_GetInventoryInfoToC")
        self.assertEqual((inventory.membership.club.code, len(inventory.membership.payments)),
                         ("", 1))
        self.assertEqual((await alice.lobby.hear("Channel_OrderTypeDayCntInfoTetrisToC")).plus, 0)

    async def test_an_item_that_brings_a_new_grade(self):
        alice = await self.player("alice")
        self.change(alice, points=10_000)
        self.assertEqual(await self.buy(alice, "PF0HT10017C001"), 0)        # 내공 +1000
        self.assertEqual((await alice.lobby.hear("Channel_OrderTypeRefreshMemberToC")).rating, 1000)
        self.assertEqual((await alice.lobby.hear("Channel_LevelUpRewardToC")).tp, 50)

    async def test_a_gift(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        for name, result in (("nobody", 1), ("bobby", 0)):
            alice.lobby.say("Channel_CheckCharacterIdExistToS", member=name)
            self.assertEqual((await alice.lobby.hear("Channel_CheckCharacterIdExistToC")).result,
                             result)
            self.assertEqual(await self.buy(alice, "PF0HT10005D003", gift=1, receiver=name,
                                            message="선물"), result)
        gift, = (await bob.lobby.hear("Shop_GetInventoryInfoToC")).gifts.items
        self.assertEqual((gift.code, gift.sender, gift.message), ("PF0HT10005D003", "alice", "선물"))
        for result in (0, 1):                                   # once
            bob.lobby.say("Shop_RequestUseGiftToS", id=gift.id, code=gift.code)
            used = await bob.lobby.hear("Shop_ResponseUseGiftToC")
            self.assertEqual((used.id, used.result), (gift.id, result))
        self.assertEqual(list(self.lobby.players["bobby"].profile.items), ["T10005"])

    async def test_a_hammer_and_a_cube(self):
        alice = await self.player("alice")
        self.change(alice, items={"T10015": Item(count=2)}, cubes=1)
        for result in (0, 1):
            alice.lobby.say("Shop_RequestUseHappyCubeHammerToS")
            opened = await alice.lobby.hear("Shop_ResponseUseHappyCubeHammerToC")
            self.assertEqual(opened.result, result)
        profile = self.lobby.players["alice"].profile
        self.assertEqual((len(profile.gifts), profile.cubes, profile.items["T10015"].count),
                         (1, 0, 1))

    async def test_emblems_and_titles(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        self.change(alice, points=50_000)
        for code in ("PD0TT20062D000", "PD0TT30077D000", "PI0TT90003U000"):
            self.assertEqual(await self.buy(alice, code), 0)
        for kind, code in (("Emblem", "T30077"), ("Alias", "T20062")):
            alice.lobby.say(f"Channel_RequestDelete{kind}ToS", code=code)
            reply = await alice.lobby.hear(f"Channel_ResponseDelete{kind}ToC")
            self.assertEqual((reply.code, reply.done), (code, 0))
        bob.lobby.say("Channel_OrderTypeGetDisplayMemberInfoTetrisToS", member="alice", kind=4)
        shown = await bob.lobby.hear("Channel_OrderTypeGetDisplayMemberInfoTetrisToC")
        grade, emblem = shown.emblems.items
        self.assertEqual((shown.kind, grade.code, shown.emblems.shown), (4, *[GRADE_EMBLEM] * 2))
        self.assertEqual((emblem.code, emblem.name, emblem.mission, shown.emblems.slots,
                          shown.titles.slots, len(shown.profile.single_modes)),
                         ("T20062", "골목대장", 0xFFFFFFFF, 4, 8, 3))
        alice.lobby.say("Channel_OrderTypeChangeDisplayMemberInfoToS", emblem="T20062",
                        title="T30077")
        alice.lobby.say("Channel_RequestDeleteEmblemToS", code="T20062")
        for emblem in ("T20062", GRADE_EMBLEM):
            change = await bob.lobby.hear("Channel_OrderTypeChangeDisplayMemberInfoToC")
            self.assertEqual((change.member, change.emblem, change.title),
                             ("alice", emblem, "T30077"))
        self.assertEqual((await alice.lobby.hear("Channel_ResponseDeleteEmblemToC")).done, 1)
        alice.lobby.say("Channel_RequestDeleteAliasToS", code="T30001")     # not hers
        self.assertEqual((await alice.lobby.hear("Channel_ResponseDeleteAliasToC")).done, 0)
        alice.lobby.say("Channel_RequestDeleteAliasToS", code="T30077")
        self.assertEqual((await alice.lobby.hear("Channel_ResponseDeleteAliasToC")).done, 1)

    async def test_another_nickname(self):
        alice, bob = await self.player("alice"), await self.player("bobby")
        for count, result in ((0, 1), (1, 0)):                  # without the item, and with it
            self.change(alice, items={"T10020": Item(count=count)})
            for _ in range(2):                                  # the client asks twice
                alice.lobby.say("Channel_OrderTypeChangeUserIdTetrisToS", member="Zed1")
            for _ in range(1 + result):
                changed = await alice.lobby.hear("Channel_OrderTypeChangeUserIdTetrisToC")
                self.assertEqual((changed.old, changed.member, changed.result),
                                 ("alice", "Zed1", result))
        self.assertEqual((await alice.lobby.hear("Channel_GetMemberInfoToC")).member, "Zed1")
        self.assertEqual((await bob.lobby.hear("Channel_DeleteMemberToC")).member, "alice")
        self.assertEqual((await bob.lobby.hear("Channel_AddMemberToC")).member, "Zed1")
        self.assertEqual(self.lobby.players["alice"].profile.items, {})


if __name__ == "__main__":
    unittest.main()
