"""Public Twitch stream state and read-only IRC over TLS."""

from __future__ import annotations

import asyncio
import re
import secrets
import ssl
from urllib.parse import urlencode

from .chat import ChatClient, ChatError, ChatMessage, LiveSource, Raid, epoch, identity, object_at, post_json

GQL_URL = "https://gql.twitch.tv/gql"
IRC_HOST = "irc.chat.twitch.tv"
IRC_PORT = 6697
CHANNEL = re.compile(r"[a-z0-9_]{1,25}\Z", re.IGNORECASE | re.ASCII)
MAX_IRC_LINE = 16 * 1024
CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
SOURCE_QUERY = """query($name:String!) {
  user(login:$name){stream {id createdAt}}
  streamPlaybackAccessToken(channelName:$name,
    params:{platform:"web",playerBackend:"mediaplayer",playerType:"site"}){value signature}
}"""
ARCHIVE_SOURCE_QUERY = SOURCE_QUERY.replace("stream {id createdAt}",
                                            "stream {id createdAt archiveVideo {id}}")
_archive_field_available = True


def channel_name(channel):
    if not CHANNEL.fullmatch(channel):
        raise ChatError("invalid_twitch_channel", permanent=True)
    return channel.lower()


def parse_source(channel, payload):
    channel = channel_name(channel)
    errors = payload.get("errors")
    if errors:
        if isinstance(errors, list) and any(
                "integrity" in str(err.get("message", "")).lower()
                for err in errors if isinstance(err, dict)):
            raise ChatError("twitch_integrity_required")
        raise ChatError("twitch_graphql_error")
    data = object_at(payload, "data")
    live = object_at(object_at(data, "user"), "stream")
    if not live:
        return None
    token = object_at(data, "streamPlaybackAccessToken")
    broadcast = identity(live.get("id"))
    value, signature = token.get("value"), token.get("signature")
    if not broadcast or not all(isinstance(item, str) and item for item in (value, signature)):
        raise ChatError("twitch_playback_unavailable")
    query = urlencode({"token": value, "sig": signature, "allow_source": "true",
                       "supported_codecs": "h264"})
    video_id = identity(object_at(live, "archiveVideo").get("id"))
    archive = (f"https://www.twitch.tv/videos/{video_id}"
               if re.fullmatch(r"[0-9]{1,24}", video_id) else None)
    return LiveSource(broadcast, f"https://usher.ttvnw.net/api/channel/hls/{channel}.m3u8?{query}",
                      epoch(live.get("createdAt")), archive_url=archive)


async def get_source(client, channel, *, with_archive=False):
    global _archive_field_available
    channel = channel_name(channel)

    async def lookup(query):
        return await post_json(client, GQL_URL, {"query": query, "variables": {"name": channel}},
                               headers={"Client-Id": CLIENT_ID}, reason="twitch_graphql")

    use_archive = with_archive and _archive_field_available
    payload = await lookup(ARCHIVE_SOURCE_QUERY if use_archive else SOURCE_QUERY)
    errors = payload.get("errors")
    if use_archive and isinstance(errors, list) and any(
            "archivevideo" in str(item.get("message", "")).lower()
            for item in errors if isinstance(item, dict)):
        # This field is optional and unsupported on some GraphQL deployments.
        _archive_field_available = False
        payload = await lookup(SOURCE_QUERY)
    return parse_source(channel, payload)


def parse_irc(line):
    tags, prefix = {}, ""
    if line.startswith("@"):
        prelude, _, line = line.partition(" ")
        tags = dict(entry.split("=", 1) for entry in prelude[1:].split(";") if "=" in entry)
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
    head, separator, tail = line.partition(" :")
    words = head.split()
    if not words:
        return tags, prefix, "", (), ""
    return tags, prefix, words[0], words[1:], tail if separator else ""


def _timestamp(tags):
    value = tags.get("tmi-sent-ts", "")
    return int(value) / 1000 if len(value) <= 16 and value.isascii() and value.isdecimal() else None


class TwitchChat(ChatClient):
    def __init__(self, channel, *, login=None, oauth_token=None, opener=None, **limits):
        super().__init__(**limits)
        self.channel = channel_name(channel)
        if bool(login) != bool(oauth_token) or (oauth_token and (
                not oauth_token.removeprefix("oauth:") or any(ch.isspace() or ord(ch) < 33 for ch in oauth_token))):
            raise ChatError("invalid_irc_credentials", permanent=True)
        self.login = channel_name(login) if login else None
        self._oauth_token = oauth_token.removeprefix("oauth:") if oauth_token else None
        self._open = opener or self._open_tls

    @staticmethod
    async def _open_tls():
        return await asyncio.open_connection(
            IRC_HOST, IRC_PORT, ssl=ssl.create_default_context(), server_hostname=IRC_HOST,
            limit=MAX_IRC_LINE,
        )

    async def _session(self):
        writer = None
        try:
            async with asyncio.timeout(12):
                reader, writer = await self._open()
                nick = self.login or f"justinfan{secrets.randbelow(10**8)}"
                if self._oauth_token:
                    writer.write(f"PASS oauth:{self._oauth_token}\r\n".encode())
                writer.write(f"NICK {nick}\r\nCAP REQ :twitch.tv/tags twitch.tv/commands\r\n"
                             f"JOIN #{self.channel}\r\n".encode())
                await writer.drain()
            await self._read(reader, writer, nick)
        except (OSError, TimeoutError) as error:
            raise ChatError("twitch_irc_timeout" if isinstance(error, TimeoutError)
                            else "twitch_irc_transport") from None
        except ValueError:
            raise ChatError("twitch_irc_line_limit") from None
        finally:
            self._coverage(False)
            if writer is not None:
                writer.close()
                try:
                    async with asyncio.timeout(2):
                        await writer.wait_closed()
                except (OSError, TimeoutError):
                    pass

    async def _read(self, reader, writer, nick):
        channel = f"#{self.channel}"
        loop = asyncio.get_running_loop()
        join_deadline = loop.time() + 15
        while True:
            async with asyncio.timeout(360 if self.connected else max(0, join_deadline - loop.time())):
                line = await reader.readline()
            if not line:
                return
            tags, prefix, command, args, message = parse_irc(line.decode("utf-8", "replace").rstrip("\r\n"))
            if command == "PING":
                reply = message or (args[0] if args else "")
                writer.write(f"PONG :{reply}\r\n".encode())
                async with asyncio.timeout(5):
                    await writer.drain()
                continue
            if command == "RECONNECT":
                return
            if command == "NOTICE" and (
                    tags.get("msg-id") in ("msg_channel_suspended", "msg_banned")
                    or "authentication failed" in message.casefold()):
                raise ChatError("twitch_irc_join_rejected", permanent=True)
            login = prefix.split("!", 1)[0]
            if (command == "JOIN" and login.casefold() == nick.casefold() and channel in (*args, message)
                    or command in ("366", "ROOMSTATE", "PRIVMSG") and channel in args):
                self._coverage(True)
            if not args or args[0] != channel:
                continue
            stamp = _timestamp(tags)
            if stamp is None:
                continue
            if command == "PRIVMSG":
                self._emit(ChatMessage(tags.get("id", ""), stamp, tags.get("user-id", ""), message),
                           login=login)
            elif command == "USERNOTICE" and tags.get("msg-id") == "raid":
                raid_id = tags.get("id") or f"raid:{stamp}:{tags.get('msg-param-login', login)}"
                self._emit(Raid(raid_id, stamp))
