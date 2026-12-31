"""High-level Telegram client and typed decorator API."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable
from contextlib import aclosing
from types import TracebackType
from typing import Any, TypeVar

from .bot import DOWNLOAD_LIMIT, BotAPITransport, Upload
from .contracts import Payload, Storage, Transport
from .errors import CapabilityUnavailable, PermissionDenied, SessionRequired
from .filters import Filter
from .models import (
    BusinessConnection,
    CallbackQuery,
    Capabilities,
    DeletedMessages,
    Event,
    Message,
    _fetch_connection,
)
from .routing import SeenMessages, multiplex
from .session import MTProtoTransport

MessageHandler = Callable[["Client", Message], Awaitable[None]]
CallbackHandler = Callable[["Client", CallbackQuery], Awaitable[None]]
DeletedHandler = Callable[["Client", DeletedMessages], Awaitable[None]]
RawHandler = Callable[["Client", Payload], Awaitable[None]]
Middleware = Callable[["Client", Event, Callable[[], Awaitable[None]]], Awaitable[None]]
_Handler = TypeVar("_Handler", bound=Callable[..., Awaitable[None]])
_MESSAGE_EVENTS = {"message", "business_message", "edited_message", "edited_business_message"}


class Client:
    """Independent Bot API, Session or Hybrid client.

    MTProto operations require a connected session and explicit grants. The
    supplied transports are owned by this client and closed on exit.
    """

    def __init__(
        self,
        bot_token: str | None = None,
        *,
        transport: Transport | None = None,
        storage: Storage | None = None,
        session: MTProtoTransport | None = None,
        grants: Iterable[str] = (),
        session_chats: Iterable[int] = (),
    ):
        if transport is not None and (bot_token is not None or storage is not None):
            raise ValueError("Configure storage and credentials on the custom transport")
        if bot_token is not None:
            transport = BotAPITransport(bot_token, storage=storage)
        if transport is None and session is None:
            raise ValueError("Provide bot_token, transport or session")
        self._bot = transport
        self._session = session
        self._grants = frozenset(grants)
        self._chats = frozenset(session_chats)
        self._seen = SeenMessages()
        self._routes: dict[str, list[tuple[tuple[Filter, ...], Callable[..., Awaitable[None]]]]] = (
            defaultdict(list)
        )
        self._middleware: list[Middleware] = []
        self._closed = False

    @property
    def session_owner(self) -> int | None:
        """Verified account attached to this client, if any."""
        return self._session.owner_id if self._session else None

    @property
    def capabilities(self) -> Capabilities:
        """Account-level grants. Chat-specific operations also check session_chats."""
        grants = self._grants if self.session_owner is not None else frozenset()
        return Capabilities(
            "create_channel" in grants,
            bool(self._chats) and "history" in grants,
            bool(self._chats) and "send_message" in grants,
            bool(self._chats) and "updates" in grants,
        )

    def _require_session(self, action: str, chat_id: int | None = None) -> MTProtoTransport:
        if not self._session or self._session.owner_id is None:
            raise SessionRequired("A verified user session is required")
        if action not in self._grants or (chat_id is not None and chat_id not in self._chats):
            raise PermissionDenied(f"Missing session grant or chat access for {action}")
        return self._session

    def _require_bot(self) -> Transport:
        if self._bot is None:
            raise CapabilityUnavailable("Bot API transport required")
        return self._bot

    async def create_channel(self, title: str, about: str = "") -> int:
        """Create a channel using the explicit create_channel grant."""
        return await self._require_session("create_channel").create_channel(title, about)

    async def send_as_user(self, chat_id: int, text: str, reply_to: int | None = None) -> int:
        """Send via a granted user session. Never used as a fallback."""
        return await self._require_session("send_message", chat_id).send_message(
            chat_id, text, reply_to
        )

    async def history(self, chat_id: int, limit: int = 20) -> list[Payload]:
        """Get recent history for an explicitly authorized chat."""
        return await self._require_session("history", chat_id).history(chat_id, limit)

    async def call(self, method: str, **params: Any) -> Any:
        """Low-level Bot API escape hatch. Treat raw calls as privileged."""
        return await self._require_bot().call(method, **params)

    async def get_me(self) -> Payload:
        """Return the bot account through Bot API getMe."""
        result: Payload = await self.call("getMe")
        return result

    async def get_business_connection(self, connection_id: str) -> BusinessConnection:
        """Resolve the current owner and rights without stale cache fallback."""
        return await _fetch_connection(self, connection_id)

    async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> Payload:
        """Send via Bot API with optional business_connection_id."""
        return await self._send("sendMessage", chat_id, text=text, **kwargs)

    async def edit_message(
        self, chat_id: int, message_id: int, text: str, **kwargs: Any
    ) -> Payload:
        """Edit a Bot API message, enforcing business reply rights when supplied."""
        return await self._send(
            "editMessageText", chat_id, message_id=message_id, text=text, **kwargs
        )

    async def delete_message(self, chat_id: int, message_id: int, **kwargs: Any) -> Payload:
        """Delete a Bot API message, checking business delete rights when supplied."""
        connection = kwargs.pop("business_connection_id", None)
        if kwargs:
            raise PermissionDenied("Message routing cannot be overridden")
        if connection:
            if chat_id <= 0:
                raise PermissionDenied("Connected bot operations require a private chat")
            conn = await self.get_business_connection(connection)
            if not ({"can_delete_all_messages", "can_delete_sent_messages"} & conn.rights):
                conn.require("can_delete_all_messages")
            result: Payload = await self.call(
                "deleteBusinessMessages",
                business_connection_id=connection,
                message_ids=[message_id],
            )
            return result
        deleted: Payload = await self.call("deleteMessage", chat_id=chat_id, message_id=message_id)
        return deleted

    async def _send(self, method: str, chat_id: int, **kwargs: Any) -> Payload:
        if connection := kwargs.get("business_connection_id"):
            if chat_id <= 0:
                raise PermissionDenied("Connected bot operations require a private chat")
            (await self.get_business_connection(connection)).require("can_reply")
        result: Payload = await self.call(method, chat_id=chat_id, **kwargs)
        return result

    async def send_photo(
        self, chat_id: int, photo: bytes | str | Upload, caption: str = "", **kwargs: Any
    ) -> Payload:
        """Send photo bytes, an Upload, a Telegram file ID or a public URL."""
        image = Upload(photo, "photo.png") if isinstance(photo, bytes) else photo
        return await self._send("sendPhoto", chat_id, photo=image, caption=caption, **kwargs)

    async def send_file(
        self, chat_id: int, file: bytes | str | Upload, caption: str = "", **kwargs: Any
    ) -> Payload:
        """Send a document. Pass Upload to preserve a custom file name."""
        return await self._send("sendDocument", chat_id, document=file, caption=caption, **kwargs)

    async def download(self, file_id: str, max_bytes: int = DOWNLOAD_LIMIT) -> bytes:
        """Return at most max_bytes from Telegram. Larger files raise FileTooLarge."""
        return await self._require_bot().download(file_id, max_bytes)

    def _register(
        self, name: str, predicates: tuple[Filter, ...] = ()
    ) -> Callable[[_Handler], _Handler]:
        def register(handler: _Handler) -> _Handler:
            self._routes[name].append((predicates, handler))
            return handler

        return register

    def on_message(self, *predicates: Filter) -> Callable[[MessageHandler], MessageHandler]:
        """Handle new direct bot or explicitly granted session messages."""
        return self._register("message", predicates)

    def on_business_message(
        self, *predicates: Filter
    ) -> Callable[[MessageHandler], MessageHandler]:
        """Handle new connected-account messages, excluding bot echoes."""
        return self._register("business_message", predicates)

    def on_edited_message(self, *predicates: Filter) -> Callable[[MessageHandler], MessageHandler]:
        """Handle edited direct Bot API messages."""
        return self._register("edited_message", predicates)

    def on_edited_business_message(
        self, *predicates: Filter
    ) -> Callable[[MessageHandler], MessageHandler]:
        """Handle edited connected-account messages, excluding bot echoes."""
        return self._register("edited_business_message", predicates)

    def on_deleted_business_messages(self) -> Callable[[DeletedHandler], DeletedHandler]:
        """Handle removals from an enabled connected chat."""
        return self._register("deleted_business_messages")

    def on_callback_query(self) -> Callable[[CallbackHandler], CallbackHandler]:
        """Handle callback queries from inline keyboards."""
        return self._register("callback_query")

    def on_event(self, name: str) -> Callable[[RawHandler], RawHandler]:
        """Handle an exact Bot API update kind as its raw inner object."""
        return self._register("raw:" + name)

    def middleware(self, handler: Middleware) -> Middleware:
        """Wrap typed dispatch. Await call_next() once to pass an event on."""
        self._middleware.append(handler)
        return handler

    async def _invoke(self, name: str, event: Event, raw: Payload) -> None:
        async def route(index: int = 0) -> None:
            if index < len(self._middleware):
                called = False

                async def next_handler() -> None:
                    nonlocal called
                    if called:
                        raise RuntimeError("Middleware continued twice")
                    called = True
                    await route(index + 1)

                await self._middleware[index](self, event, next_handler)
                return
            for predicates, handler in self._routes.get(name, ()):
                if not isinstance(event, Message) or all(
                    predicate(event) for predicate in predicates
                ):
                    await handler(self, event)
            for _, handler in self._routes.get("raw:" + name, ()):
                await handler(self, raw)

        await route()

    async def dispatch(self, update: Payload) -> None:
        """Process one trusted update from polling or a verified webhook."""
        via_session = update.get("transport") == "mtproto"
        for name, raw in update.items():
            if name in {"update_id", "transport"} or not isinstance(raw, dict):
                continue
            if name not in self._routes and f"raw:{name}" not in self._routes:
                continue
            event: Event = raw
            if name in _MESSAGE_EVENTS:
                conn = None
                if raw.get("sender_business_bot") or raw.get("from", {}).get("is_bot"):
                    return
                if via_session:
                    if (
                        name != "message"
                        or not self.capabilities.can_receive_outgoing
                        or raw["chat"]["id"] not in self._chats
                        or raw.get("from", {}).get("id") != self.session_owner
                    ):
                        return
                elif "business" in name:
                    if not raw.get("business_connection_id") or raw["chat"]["type"] != "private":
                        return
                    conn = await self.get_business_connection(raw["business_connection_id"])
                    if not conn.is_enabled:
                        return
                elif raw.get("business_connection_id"):
                    return
                event = Message(self, raw, conn, via_session, edited=name.startswith("edited"))
                if event.out and event.sender_id is not None and not event.edited:
                    if self._seen.duplicate(event.sender_id, event.chat_id, event.id):
                        return
            elif name == "deleted_business_messages" and name in self._routes:
                if raw.get("chat", {}).get("type") != "private" or not raw.get(
                    "business_connection_id"
                ):
                    return
                conn = await self.get_business_connection(raw["business_connection_id"])
                if not conn.is_enabled:
                    return
                event = DeletedMessages(self, raw, conn)
            elif name == "callback_query":
                event = CallbackQuery(self, raw)
            await self._invoke(name, event, raw)
            return

    async def _session_updates(self) -> AsyncGenerator[Payload, None]:
        session = self._require_session("updates")
        async with aclosing(session.updates()) as updates:
            async for event in updates:
                if event["message"]["chat"]["id"] in self._chats:
                    yield event

    async def updates(self) -> AsyncGenerator[Payload, None]:
        """Raw stream. Call dispatch for filtering, middleware and deduplication."""
        sources = [self._bot.updates()] if self._bot else []
        if self.capabilities.can_receive_outgoing:
            sources.append(self._session_updates())
        if not sources:
            raise PermissionDenied("No enabled update source")
        async with aclosing(multiplex(*sources)) as stream:
            async for update in stream:
                yield update

    async def start(self) -> None:
        """Dispatch sequentially until cancellation, shutdown or a handler error."""
        try:
            async with aclosing(self.updates()) as stream:
                async for update in stream:
                    await self.dispatch(update)
        finally:
            await self.close()

    def run(self) -> None:
        """Start a standalone event loop. Inside asyncio use await start()."""
        asyncio.run(self.start())

    async def close(self) -> None:
        """Release both transports without revoking saved sessions."""
        if not self._closed:
            self._closed = True
            try:
                if self._bot:
                    await self._bot.close()
            finally:
                if self._session:
                    await self._session.close()

    async def __aenter__(self) -> Client:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()
