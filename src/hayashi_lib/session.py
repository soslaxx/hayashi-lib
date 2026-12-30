"""Optional Telethon transport. Secrets are only ever held in memory."""

import asyncio
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from contextlib import contextmanager, suppress
from typing import Any

from .contracts import Payload
from .errors import (
    ConnectionInvalid,
    HayashiError,
    PermissionDenied,
    RetryAfter,
    SessionRequired,
    TransportError,
)


def _normalize(message: Any) -> Payload:
    return {
        "message_id": message.id,
        "chat": {
            "id": message.chat_id,
            "type": "private" if message.is_private else "group" if message.is_group else "channel",
        },
        "from": {"id": message.sender_id},
        "date": int(message.date.timestamp()),
        "text": message.raw_text or "",
    }


@contextmanager
def _translate_errors() -> Iterator[None]:
    from telethon import errors

    try:
        yield
    except HayashiError:
        raise
    except errors.FloodWaitError as exc:
        raise RetryAfter(int(exc.seconds)) from None
    except (errors.ForbiddenError, errors.PasswordHashInvalidError):
        raise PermissionDenied("Telegram refused authorization or access") from None
    except errors.UnauthorizedError:
        raise ConnectionInvalid("Authorization expired") from None
    except (errors.RPCError, OSError, ValueError, TypeError):
        raise TransportError("MTProto operation failed") from None


class MTProtoTransport:
    """One user per adapter. Use only inside a trusted, permission-checked service."""

    def __init__(self, api_id: int, api_hash: str, session: str | None = None):
        try:
            from telethon import TelegramClient
            from telethon.sessions import StringSession
        except ImportError:
            raise SessionRequired("Install hayashi-lib[session] for MTProto") from None

        try:
            memory = StringSession(session)
        except Exception:
            raise ConnectionInvalid("Invalid serialized session") from None
        self._client = TelegramClient(
            memory,
            api_id,
            api_hash,
            flood_sleep_threshold=0,
            auto_reconnect=True,
            request_retries=1,
            connection_retries=5,
            sequential_updates=True,
        )
        self._restored = bool(session)
        self._owner: int | None = None
        self._sent: deque[tuple[int, int]] = deque(maxlen=1024)
        self._lock = asyncio.Lock()
        self._listening = False

    @property
    def owner_id(self) -> int | None:
        """Verified account ID, cleared on disconnect."""
        return self._owner

    async def _verify(self, owner_id: int) -> int:
        me = await self._client.get_me()
        if not me:
            raise ConnectionInvalid("Telegram session is unauthorized")
        if me.id != owner_id or getattr(me, "bot", False):
            raise PermissionDenied("The signed-in account does not match the requested user")
        self._owner = owner_id
        return owner_id

    async def connect(self, owner_id: int) -> int:
        """Restore an existing session without triggering interactive sign-in."""
        if owner_id <= 0 or not self._restored:
            raise ConnectionInvalid("A saved user session and owner ID are required")
        try:
            with _translate_errors():
                await self._client.connect()
                return await self._verify(owner_id)
        except BaseException:
            await self.close()
            raise

    async def login_qr(
        self,
        owner_id: int,
        show_qr: Callable[[str], Awaitable[None]],
        password: Callable[[], Awaitable[str]],
    ) -> str:
        """One short-lived QR login. Return sensitive session material to the caller.

        Use only on a trusted local interface. The display callback must return
        promptly. A new attempt requires a new transport and a new QR code.
        """
        from telethon.errors import SessionPasswordNeededError

        if owner_id <= 0 or self._restored or self._owner is not None:
            raise PermissionDenied("QR login requires a fresh adapter and a valid owner")
        self._restored = True
        try:
            with _translate_errors():
                await self._client.connect()
                qr = await self._client.qr_login()
                # Telethon needs a waiter installed before the user scans.
                waiter = asyncio.create_task(qr.wait())
                try:
                    await asyncio.sleep(0)
                    async with asyncio.timeout(30):
                        await show_qr(qr.url)
                    await waiter
                except SessionPasswordNeededError:
                    async with asyncio.timeout(120):
                        await self._client.sign_in(password=await password())
                except TimeoutError:
                    raise ConnectionInvalid("QR login expired. Start a new login.") from None
                finally:
                    if not waiter.done():
                        waiter.cancel()
                    await asyncio.gather(waiter, return_exceptions=True)
                await self._verify(owner_id)
                value: str = self._client.session.save()
                if not value:
                    raise ConnectionInvalid("No session was established")
                return value
        except BaseException:
            # Never keep a freshly issued authorization for another account.
            with suppress(Exception):
                async with asyncio.timeout(10):
                    await self._client.log_out()
            await self.close()
            raise

    def _require_owner(self) -> int:
        if self._owner is None or not self._client.is_connected():
            raise SessionRequired("Connect a verified Telegram account first")
        return self._owner

    async def create_channel(self, title: str, about: str = "", *, megagroup: bool = False) -> int:
        """Create a channel or supergroup. Return its marked peer ID."""
        from telethon import functions, utils

        self._require_owner()
        with _translate_errors():
            result = await self._client(
                functions.channels.CreateChannelRequest(
                    title=title,
                    about=about,
                    broadcast=not megagroup,
                    megagroup=megagroup,
                )
            )
            if not getattr(result, "chats", None):
                raise TransportError("No channel returned by Telegram")
            return int(utils.get_peer_id(result.chats[0]))

    async def send_message(self, chat_id: int, text: str, reply_to: int | None = None) -> int:
        """Send plain text as this account and suppress its own outgoing echo."""
        self._require_owner()
        async with self._lock:
            with _translate_errors():
                message = await self._client.send_message(
                    chat_id,
                    text,
                    reply_to=reply_to,
                    parse_mode=None,
                )
                self._sent.append((chat_id, message.id))
                return int(message.id)

    async def history(self, chat_id: int, limit: int = 20) -> list[Payload]:
        """Read a bounded batch of normalized messages, newest first."""
        self._require_owner()
        if not 1 <= limit <= 100:
            raise ValueError("limit must be in 1..100")
        with _translate_errors():
            result = await self._client.get_messages(chat_id, limit=limit)
            return [_normalize(item) for item in result if item and item.date]

    async def updates(self) -> AsyncGenerator[Payload, None]:
        """Yield outgoing, manually authored messages only. The queue is bounded."""
        from telethon import events

        owner = self._require_owner()
        if self._listening:
            raise RuntimeError("Only one session consumer is allowed")
        queue: asyncio.Queue[Payload] = asyncio.Queue(maxsize=256)

        async def receive(event: Any) -> None:
            m = event.message
            if (
                not m.out
                or m.sender_id != owner
                or not m.chat_id
                or m.via_bot_id
                or m.fwd_from
                or getattr(m, "via_business_bot_id", None)
            ):
                return
            async with self._lock:
                if (m.chat_id, m.id) in self._sent:
                    return
            await queue.put({"transport": "mtproto", "message": _normalize(m)})

        self._client.add_event_handler(receive, events.NewMessage(outgoing=True, forwards=False))
        self._listening = True
        disconnected = self._client.disconnected
        try:
            while self._owner == owner:
                pending = asyncio.create_task(queue.get())
                try:
                    await asyncio.wait((disconnected, pending), return_when=asyncio.FIRST_COMPLETED)
                    if disconnected.done() or self._owner != owner:
                        return
                    yield pending.result()
                finally:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
        finally:
            self._client.remove_event_handler(receive)
            self._listening = False

    async def logout(self) -> None:
        """Revoke this authorization on Telegram, reporting failed revocation."""
        self._require_owner()
        try:
            with _translate_errors():
                if not await self._client.log_out():
                    raise ConnectionInvalid("Telegram did not confirm revocation")
        finally:
            await self.close()

    async def close(self) -> None:
        """Disconnect locally without revoking a reusable authorization."""
        self._owner = None
        if self._client.is_connected():
            with _translate_errors():
                await self._client.disconnect()
