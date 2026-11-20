"""Network-local fixtures for the live provider contracts."""

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "src"))

from stream import kick_live, twitch_live
from stream.chat import ChatError, ChatMessage, Coverage, Raid, refresh_master


def twitch_payload(broadcast):
    live = {"id": broadcast, "createdAt": "2026-01-01T00:00:00Z"} if broadcast else None
    return {"data": {"user": {"stream": live},
                     "streamPlaybackAccessToken": {"value": "token&value", "signature": "sig"}}}


def kick_payload(broadcast):
    live = {"id": broadcast, "created_at": "2026-01-01 00:00:00"} if broadcast else None
    return {"id": 11, "chatroom": {"id": 13}, "playback_url": "https://test.live-video.net/master",
            "livestream": live}


class SourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_optional_twitch_archive_metadata_falls_back_to_playback_query(self):
        playback = twitch_payload("one")
        playback["data"]["user"]["stream"]["archiveVideo"] = {"id": "123456"}
        self.assertEqual(twitch_live.parse_source("test", playback).archive_url,
                         "https://www.twitch.tv/videos/123456")

        calls = []

        async def mock(request):
            calls.append(json.loads(request.content)["query"])
            if "archiveVideo" in calls[-1]:
                return httpx.Response(200, json={"errors": [{"message": "Unknown field archiveVideo"}]})
            return httpx.Response(200, json=twitch_payload("one"))

        with patch.object(twitch_live, "_archive_field_available", True):
            async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
                for _ in range(2):
                    source = await twitch_live.get_source(client, "test", with_archive=True)
                    self.assertEqual(source.broadcast_id, "one")
                    self.assertIsNone(source.archive_url)
        self.assertEqual(calls, [twitch_live.ARCHIVE_SOURCE_QUERY, twitch_live.SOURCE_QUERY,
                                 twitch_live.SOURCE_QUERY])

    async def test_kick_archive_requires_explicit_broadcast_identity(self):
        video = {"uuid": "12345678-0000-4000-8000-123456789012"}
        payload = kick_payload(71)
        payload["livestream"]["video"] = video
        expected = "https://kick.com/demo/videos/12345678-0000-4000-8000-123456789012"
        self.assertEqual(kick_live.parse_source(payload, "demo").archive_url, expected)
        with patch.object(kick_live, "_metadata", return_value=payload):
            self.assertEqual(await kick_live.get_archive("demo", "71"), expected)
            self.assertIsNone(await kick_live.get_archive("demo", "72"))

    async def test_twitch_graphql_live_offline_and_changed_id(self):
        replies = [twitch_payload("one"), twitch_payload("two"), twitch_payload(None)]
        requests = []

        async def mock(request):
            requests.append(json.loads(request.content))
            self.assertEqual(request.url.host, "gql.twitch.tv")
            return httpx.Response(200, json=replies.pop(0))

        async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
            async def lookup():
                return await twitch_live.get_source(client, "Test")

            first = await lookup()
            self.assertEqual(first.broadcast_id, "one")
            params = parse_qs(urlsplit(first.master_url).query)
            self.assertEqual(params["supported_codecs"], ["h264"])
            self.assertEqual(params["token"], ["token&value"])
            self.assertNotIn("token&value", repr(first))
            with self.assertRaisesRegex(ChatError, "broadcast_changed"):
                await refresh_master(lookup, first.broadcast_id)
            self.assertIsNone(await lookup())
        self.assertEqual([req["variables"] for req in requests], [{"name": "test"}] * 3)

    async def test_kick_metadata_and_identity_validation(self):
        first = kick_live.parse_source(kick_payload(71))
        second = kick_live.parse_source(kick_payload(72))
        self.assertEqual((first.broadcast_id, first.channel_id, first.room_id), ("71", "11", "13"))
        self.assertEqual(first.started_at, 1767225600)
        self.assertIsNone(kick_live.parse_source(kick_payload(None)))

        async def lookup():
            return second

        with self.assertRaisesRegex(ChatError, "broadcast_changed"):
            await refresh_master(lookup, first.broadcast_id)
        with self.assertRaisesRegex(ChatError, "kick_live_metadata_incomplete"):
            kick_live.parse_source({**kick_payload(71), "chatroom": {"id": "../12"}})

    async def test_kick_guest_grant_uses_same_client_and_rejects_foreign_socket(self):
        calls = []

        async def mock(request):
            calls.append((request.url.path, json.loads(request.content)))
            if len(calls) == 1:
                data = {"connections": [{"provider": "centrifugo", "credentials": {
                    "url": "wss://realtime.us-east.platform.kick.com/connection/websocket",
                }}]}
            else:
                data = {"token": "granted"}
            return httpx.Response(200, json={"data": data})

        async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as client:
            url, token = await kick_live.guest_credentials(client, "11")
        self.assertEqual(urlsplit(url).hostname, "realtime.us-east.platform.kick.com")
        self.assertEqual(token, "granted")
        self.assertEqual(calls[0][1]["client"]["id"], calls[1][1]["client_id"])
        for url in ("ws://realtime.us-east.platform.kick.com/stream",
                    "wss://realtime.us-east.platform.kick.com.example.test/stream",
                    "wss://user@realtime.us-east.platform.kick.com/stream"):
            with self.subTest(url=url), self.assertRaisesRegex(ChatError, "unexpected_websocket"):
                kick_live._check_socket(url)


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_twitch_tags_ping_raid_reconnect_filters_and_replayed_id(self):
        connections, commands, events = 0, [], []
        received = asyncio.Event()
        servers = set()

        def message(identity, login="human", text="one"):
            return (f"@id={identity};user-id=117;tmi-sent-ts=1767225600123 "
                    f":{login}!{login}@test PRIVMSG #demo :{text}\r\n")

        async def handle(reader, writer):
            nonlocal connections
            task = asyncio.current_task()
            servers.add(task)
            connections += 1
            number = connections
            try:
                commands.extend([(await reader.readline()).decode().strip() for _ in range(3)])
                data = ":tmi 366 guest #demo :joined\r\nPING :test\r\n"
                writer.write(data.encode())
                await writer.drain()
                commands.append((await reader.readline()).decode().strip())
                if number == 1:
                    data = (message("first") + message("bot-first", "nightbot")
                            + "@id=raid-1;msg-id=raid;tmi-sent-ts=1767225600124 "
                              ":tmi USERNOTICE #demo :raid\r\n:tmi RECONNECT\r\n")
                else:
                    data = message("first") + message("second", text="two")
                writer.write(data.encode())
                await writer.drain()
                if number > 1:
                    await reader.read()
            finally:
                writer.close()
                await writer.wait_closed()
                servers.discard(task)

        def emit(event):
            events.append(event)
            if isinstance(event, ChatMessage) and event.id == "second":
                received.set()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            async def open_local():
                return await asyncio.open_connection("127.0.0.1", port)
            client = twitch_live.TwitchChat("demo", opener=open_local, retry_base=0)
            task = asyncio.create_task(client.run(emit))
            try:
                async with asyncio.timeout(8):
                    await received.wait()
            finally:
                task.cancel()
                await asyncio.gather(task, *servers, return_exceptions=True)
        self.assertEqual(client.reconnects, 1)
        self.assertEqual([event.connected for event in events if isinstance(event, Coverage)],
                         [True, False, True, False])
        messages = [event for event in events if isinstance(event, ChatMessage)]
        self.assertEqual([(item.id, item.uid, item.text) for item in messages],
                         [("first", "117", "one"), ("second", "117", "two")])
        self.assertEqual(messages[0].t_server, 1767225600.123)
        self.assertEqual([item.id for item in events if isinstance(item, Raid)], ["raid-1"])
        self.assertEqual(commands.count("PONG :test"), 2)
        self.assertEqual(commands.count("JOIN #demo"), 2)

    async def test_kick_subscribe_ping_disconnect_and_dedup(self):
        events, sent, connections = [], [], 0
        received = asyncio.Event()
        grants = 0

        def pub(identity, *, login="viewer"):
            return {"push": {"channel": "chatrooms.13.v2", "pub": {"data": {
                "event": "App\\Events\\ChatMessageEvent", "data": json.dumps({
                    "id": identity, "created_at": "2026-01-01 00:00:00",
                    "sender": {"id": 47, "username": login}, "content": "sample",
                }),
            }}}}

        async def handle(socket):
            nonlocal connections
            connections += 1
            number = connections
            sent.append(json.loads(await socket.recv()))
            await socket.send(json.dumps({"id": 1, "connect": {"ping": 25}}))
            sent.append(json.loads(await socket.recv()))
            await socket.send("{}")
            sent.append(json.loads(await socket.recv()))
            replies = [{"id": 2, "subscribe": {}}, pub("first"), pub("bot", login="Botrix")]
            if number == 2:
                replies.extend([pub("first"), pub("second")])
            await socket.send("\n".join(map(json.dumps, replies)))
            if number == 1:
                await socket.close(code=1001)
            else:
                await socket.wait_closed()

        def emit(event):
            events.append(event)
            if isinstance(event, ChatMessage) and event.id == "second":
                received.set()

        async with serve(handle, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async def grant():
                nonlocal grants
                grants += 1
                return f"ws://127.0.0.1:{port}", "guest"
            client = kick_live.KickChat(11, 13, credentials=grant, opener=connect, retry_base=0)
            task = asyncio.create_task(client.run(emit))
            try:
                async with asyncio.timeout(8):
                    await received.wait()
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertEqual((grants, client.reconnects), (2, 1))
        self.assertEqual([item.connected for item in events if isinstance(item, Coverage)],
                         [True, False, True, False])
        self.assertEqual([item.id for item in events if isinstance(item, ChatMessage)], ["first", "second"])
        self.assertEqual(sent.count({}), 2)
        self.assertEqual(sent.count({"id": 2, "subscribe": {"channel": "chatrooms.13.v2"}}), 2)


if __name__ == "__main__":
    unittest.main()
