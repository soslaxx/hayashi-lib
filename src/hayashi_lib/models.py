"""Immutable connection snapshots and context-bound message operations."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .contracts import Payload
from .errors import (
    CapabilityUnavailable,
    ConnectionInvalid,
    MessageEditUnavailable,
    PermissionDenied,
)

if TYPE_CHECKING:
    from .client import Client


@dataclass(frozen=True, slots=True)
class BusinessConnection:
    """A snapshot of Telegram's authorization, never a global current account."""

    id: str
    owner_id: int
    is_enabled: bool
    rights: frozenset[str]

    @classmethod
    def parse(cls, raw: Payload) -> BusinessConnection:
        """Read the modern BusinessBotRights object and fail closed."""
        if not isinstance(raw, dict) or not isinstance(raw.get("user"), dict):
            raise ConnectionInvalid("Malformed business connection")
        owner = raw["user"].get("id")
        grants = raw.get("rights", {})
        connection = raw.get("id")
        if (
            type(owner) is not int
            or owner <= 0
            or not isinstance(connection, str)
            or not connection
            or not isinstance(grants, dict)
        ):
            raise ConnectionInvalid("Malformed business connection")
        rights = frozenset(k for k, v in grants.items() if v is True)
        return cls(connection, owner, raw.get("is_enabled") is True, rights)

    @property
    def can_reply(self) -> bool:
        """Account-level permission. Telegram also checks the chat's 24h window."""
        return self.is_enabled and "can_reply" in self.rights

    def require(self, right: str, owner_id: int | None = None) -> None:
        """Validate current owner, status and a Telegram right."""
        if not self.is_enabled or (owner_id is not None and self.owner_id != owner_id):
            raise ConnectionInvalid("Business connection disabled or owner changed")
        if right not in self.rights:
            raise PermissionDenied(f"Missing business permission: {right}")


async def _fetch_connection(client: Client, connection_id: str) -> BusinessConnection:
    raw = await client.call("getBusinessConnection", business_connection_id=connection_id)
    conn = BusinessConnection.parse(raw)
    if conn.id != connection_id:
        raise ConnectionInvalid("Telegram returned a different connection")
    return conn


@dataclass(frozen=True, slots=True)
class Capabilities:
    """Session capabilities explicitly enabled for the high-level client."""

    can_create_channel: bool
    can_read_history: bool
    can_send_as_user: bool
    can_receive_outgoing: bool


@dataclass(frozen=True, slots=True)
class CallbackQuery:
    """A callback is not authorization. Check sender_id before acting."""

    _client: Client = field(repr=False)
    raw: Payload = field(repr=False)

    @property
    def sender_id(self) -> int:
        return int(self.raw["from"]["id"])

    @property
    def data(self) -> str:
        return str(self.raw.get("data", ""))

    async def answer(self, text: str = "", *, show_alert: bool = False) -> None:
        """Acknowledge this callback with an optional notification."""
        await self._client.call(
            "answerCallbackQuery",
            callback_query_id=self.raw["id"],
            text=text,
            show_alert=show_alert,
        )


@dataclass(frozen=True, slots=True)
class Message:
    """Message bound to a concrete chat and, where applicable, business owner."""

    _client: Client = field(repr=False)
    raw: Payload = field(repr=False)
    connection: BusinessConnection | None = None
    via_session: bool = False
    _generated: bool = False
    edited: bool = False

    @property
    def id(self) -> int:
        return int(self.raw["message_id"])

    @property
    def chat_id(self) -> int:
        return int(self.raw["chat"]["id"])

    @property
    def sender_id(self) -> int | None:
        sender = self.raw.get("from", {}).get("id")
        return sender if type(sender) is int else None

    @property
    def text(self) -> str:
        return str(self.raw.get("text") or self.raw.get("caption") or "")

    @property
    def raw_text(self) -> str:
        return self.text

    @property
    def args(self) -> str:
        """Unparsed argument string following the first whitespace-delimited token."""
        parts = self.text.split(maxsplit=1)
        return parts[1] if len(parts) > 1 else ""

    @property
    def out(self) -> bool:
        """True only for a manually authored outgoing account message."""
        if self._generated or any(
            self.raw.get(k)
            for k in ("sender_business_bot", "via_bot", "forward_origin", "is_automatic_forward")
        ):
            return False
        if self.via_session:
            return self.sender_id is not None and self.sender_id == self._client.session_owner
        return bool(
            self.connection
            and self.connection.is_enabled
            and self.sender_id == self.connection.owner_id
        )

    @property
    def business_connection_id(self) -> str | None:
        return self.connection.id if self.connection else None

    @property
    def is_private(self) -> bool:
        return bool(self.raw["chat"]["type"] == "private")

    async def _authorize(self, right: str = "can_reply") -> Payload:
        if self.connection is None:
            return {}
        if not self.is_private:
            raise PermissionDenied("Connected bot operations require a private chat")
        conn = await self._client.get_business_connection(self.connection.id)
        conn.require(right, self.connection.owner_id)
        return {"business_connection_id": conn.id}

    async def _send(self, text: str, reply_to: int | None, **kwargs: Any) -> Message:
        if self.via_session:
            if kwargs:
                raise CapabilityUnavailable("Session messages support plain text only")
            mid = await self._client.send_as_user(self.chat_id, text, reply_to)
            raw = {
                "message_id": mid,
                "chat": self.raw["chat"],
                "text": text,
                "from": {"id": self._client.session_owner},
            }
        else:
            params = await self._authorize()
            if "business_connection_id" in kwargs or "reply_parameters" in kwargs:
                raise PermissionDenied("Message routing cannot be overridden")
            if reply_to is not None:
                params["reply_parameters"] = {"message_id": reply_to}
            raw = await self._client.call(
                "sendMessage", chat_id=self.chat_id, text=text, **params, **kwargs
            )
        return Message(self._client, raw, self.connection, self.via_session, True)

    async def answer(self, text: str, **kwargs: Any) -> Message:
        """Send to this chat using its original transport."""
        return await self._send(text, None, **kwargs)

    respond = answer

    async def reply(self, text: str, **kwargs: Any) -> Message:
        """Quote this message on its original transport."""
        return await self._send(text, self.id, **kwargs)

    async def _reply_media(self, method: str, **kwargs: Any) -> Message:
        if self.via_session:
            raise CapabilityUnavailable("Session messages support plain text only")
        if "business_connection_id" in kwargs or "reply_parameters" in kwargs:
            raise PermissionDenied("Message routing cannot be overridden")
        params = await self._authorize()
        raw = await self._client.call(
            method,
            chat_id=self.chat_id,
            reply_parameters={"message_id": self.id},
            **params,
            **kwargs,
        )
        return Message(self._client, raw, self.connection, _generated=True)

    async def reply_photo(self, photo: bytes | str, caption: str = "", **kwargs: Any) -> Message:
        """Reply with a photograph."""
        return await self._reply_media("sendPhoto", photo=photo, caption=caption, **kwargs)

    async def reply_video(self, video: bytes | str, caption: str = "", **kwargs: Any) -> Message:
        """Reply with a video."""
        return await self._reply_media("sendVideo", video=video, caption=caption, **kwargs)

    async def reply_voice(self, voice: bytes | str, caption: str = "", **kwargs: Any) -> Message:
        """Reply with a voice note."""
        return await self._reply_media("sendVoice", voice=voice, caption=caption, **kwargs)

    async def reply_video_note(self, video_note: bytes | str, **kwargs: Any) -> Message:
        """Reply with a round video message."""
        return await self._reply_media("sendVideoNote", video_note=video_note, **kwargs)

    async def reply_dice(self, emoji: str = "🎲") -> Message:
        """Reply with a Telegram dice animation."""
        return await self._reply_media("sendDice", emoji=emoji)

    async def mark_read(self) -> None:
        """Mark an incoming business message as read if explicitly permitted."""
        if not self.connection or self.out:
            raise CapabilityUnavailable("An incoming business message is required")
        params = await self._authorize("can_read_messages")
        await self._client.call(
            "readBusinessMessage", chat_id=self.chat_id, message_id=self.id, **params
        )

    async def edit(self, text: str, **kwargs: Any) -> Message:
        """Edit via Bot API. A rejected edit never silently posts a new message."""
        if self.via_session:
            raise CapabilityUnavailable("Session edits are unavailable")
        if (
            self.connection
            and not self.raw.get("sender_business_bot")
            and not self.raw.get("reply_markup")
        ):
            if time.time() - self.raw["date"] >= 48 * 3600:
                raise MessageEditUnavailable("Business edit window expired")
        if "business_connection_id" in kwargs:
            raise PermissionDenied("Message routing cannot be overridden")
        params = await self._authorize()
        raw = await self._client.call(
            "editMessageText",
            chat_id=self.chat_id,
            message_id=self.id,
            text=text,
            **params,
            **kwargs,
        )
        return Message(self._client, raw, self.connection)

    async def delete(self) -> None:
        """Delete through the correct Bot API endpoint."""
        if self.via_session:
            raise CapabilityUnavailable("Session deletes are unavailable")
        if self.connection:
            own = self.raw.get("sender_business_bot", {}).get("id")
            right = "can_delete_all_messages"
            if own and own == (await self._client.call("getMe"))["id"]:
                current = await self._client.get_business_connection(self.connection.id)
                if "can_delete_sent_messages" in current.rights:
                    right = "can_delete_sent_messages"
            params = await self._authorize(right)
            await self._client.call("deleteBusinessMessages", message_ids=[self.id], **params)
        else:
            await self._client.call("deleteMessage", chat_id=self.chat_id, message_id=self.id)

    async def get_reply_message(self) -> Message | None:
        """Return the embedded reply only. No chat history lookup is implicit."""
        reply = self.raw.get("reply_to_message")
        if reply is None or reply.get("chat", {}).get("id") != self.chat_id:
            return None
        return Message(self._client, reply, self.connection, self.via_session)

    async def download_media(self, max_bytes: int = 20 * 1024 * 1024) -> bytes:
        """Bounded download of a document, photo, audio, video, sticker or voice note."""
        if self.via_session:
            raise CapabilityUnavailable("No Bot API file ID on a session message")
        media = self.raw.get("photo", [None])[-1]
        for kind in ("document", "voice", "video", "video_note", "audio", "sticker", "animation"):
            if kind in self.raw:
                media = self.raw[kind]
                break
        if not media:
            raise CapabilityUnavailable("No supported media attached")
        return await self._client.download(media["file_id"], max_bytes=max_bytes)


@dataclass(frozen=True, slots=True)
class DeletedMessages:
    """Business messages removed from a connected chat."""

    _client: Client = field(repr=False)
    raw: Payload = field(repr=False)
    connection: BusinessConnection | None = None

    @property
    def business_connection_id(self) -> str | None:
        return self.connection.id if self.connection else None

    @property
    def chat_id(self) -> int:
        return int(self.raw["chat"]["id"])

    @property
    def message_ids(self) -> tuple[int, ...]:
        return tuple(int(item) for item in self.raw.get("message_ids", ()))

    @property
    def deleted_ids(self) -> tuple[int, ...]:
        return self.message_ids


Event = Message | CallbackQuery | DeletedMessages | Payload
