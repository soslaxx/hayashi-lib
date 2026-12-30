"""Offline adapters with real Telethon types and a simulated Telegram client."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telethon import errors, functions, types, utils

from hayashi_lib import (
    ConnectionInvalid,
    MTProtoTransport,
    PermissionDenied,
    RetryAfter,
    SessionRequired,
    TransportError,
)


def telegram_message(**kwargs):
    fields = dict(
        id=1,
        sender_id=42,
        chat_id=200,
        raw_text=".ping",
        date=datetime.now(UTC),
        is_private=True,
        out=True,
        via_bot_id=None,
        via_business_bot_id=None,
        fwd_from=None,
    )
    fields.update(kwargs)
    return SimpleNamespace(**fields)


@pytest.fixture
async def adapter(monkeypatch):
    backend = AsyncMock()
    backend.is_connected = MagicMock(return_value=True)
    backend.session = SimpleNamespace(save=lambda: "test-only")
    backend.get_me.return_value = SimpleNamespace(id=42, bot=False)
    backend.qr_login.return_value = SimpleNamespace(url="qr", wait=AsyncMock())
    backend.disconnected = asyncio.get_running_loop().create_future()
    backend.add_event_handler = MagicMock()
    backend.remove_event_handler = MagicMock()
    backend.log_out.return_value = True
    monkeypatch.setattr("telethon.TelegramClient", MagicMock(return_value=backend))
    account = MTProtoTransport(1, "placeholder")
    return account, backend


async def test_two_factor_challenge_verified_then_restored(adapter):
    account, backend = adapter
    qr = backend.qr_login.return_value

    async def show(url):
        assert qr.wait.await_count == 1
        assert url == "qr"

    qr.wait.side_effect = errors.SessionPasswordNeededError(None)
    assert await account.login_qr(42, show, AsyncMock(return_value="test")) == "test-only"
    assert account.owner_id == 42
    backend.sign_in.assert_awaited_once_with(password="test")
    with pytest.raises(PermissionDenied):
        await account.login_qr(42, show, AsyncMock())
    await account.close()
    assert account.owner_id is None
    with pytest.raises(SessionRequired):
        await account.history(200)
    assert await account.connect(42) == 42
    await account.logout()
    assert account.owner_id is None
    backend.log_out.assert_awaited_once()


async def test_wrong_account_revoked(adapter):
    account, backend = adapter
    with pytest.raises(PermissionDenied):
        await account.login_qr(43, AsyncMock(), AsyncMock())
    backend.log_out.assert_awaited_once()
    assert account.owner_id is None
    backend.disconnect.assert_awaited_once()


async def test_expired_login_is_not_replayed(adapter):
    account, backend = adapter
    backend.qr_login.return_value.wait.side_effect = TimeoutError()
    with pytest.raises(ConnectionInvalid):
        await account.login_qr(42, AsyncMock(), AsyncMock())
    with pytest.raises(PermissionDenied):
        await account.login_qr(42, AsyncMock(), AsyncMock())
    assert account.owner_id is None


async def test_restore_validation_and_revocation_failure(adapter):
    account, backend = adapter
    with pytest.raises(ConnectionInvalid):
        await account.connect(42)
    with pytest.raises(ConnectionInvalid):
        MTProtoTransport(1, "placeholder", "not-a-session")
    await account.login_qr(42, AsyncMock(), AsyncMock())
    backend.log_out.return_value = False
    with pytest.raises(ConnectionInvalid):
        await account.logout()
    assert account.owner_id is None
    backend.get_me.return_value = None
    with pytest.raises(ConnectionInvalid):
        await account.connect(42)
    assert account.owner_id is None


async def test_channel_history_and_floodwait(adapter):
    account, backend = adapter
    await account.login_qr(42, AsyncMock(), AsyncMock())
    channel = types.PeerChannel(525)
    backend.return_value = SimpleNamespace(chats=[channel])
    assert await account.create_channel("test") == utils.get_peer_id(channel)
    request = backend.await_args.args[0]
    assert isinstance(request, functions.channels.CreateChannelRequest)
    assert request.broadcast and not request.megagroup
    backend.return_value = SimpleNamespace(chats=[])
    with pytest.raises(TransportError):
        await account.create_channel("unavailable")
    backend.get_messages.return_value = [telegram_message(), None]
    assert (await account.history(200))[0]["text"] == ".ping"
    with pytest.raises(ValueError):
        await account.history(200, 101)
    backend.get_messages.side_effect = errors.FloodWaitError(None, capture=240)
    with pytest.raises(RetryAfter) as wait:
        await account.history(200)
    assert wait.value.seconds == 240
    backend.get_messages.side_effect = errors.ForbiddenError(None, "sensitive")
    with pytest.raises(PermissionDenied) as caught:
        await account.history(200)
    assert "sensitive" not in repr(caught.value)
    backend.get_messages.side_effect = errors.UnauthorizedError(None, "sensitive")
    with pytest.raises(ConnectionInvalid):
        await account.history(200)
    backend.get_messages.side_effect = OSError("sensitive")
    with pytest.raises(TransportError):
        await account.history(200)


async def test_outgoing_stream_and_loop_suppression(adapter):
    account, backend = adapter
    await account.login_qr(42, AsyncMock(), AsyncMock())
    backend.send_message.return_value = telegram_message(id=77)
    assert await account.send_message(200, "response") == 77
    started = asyncio.Event()
    backend.add_event_handler.side_effect = lambda *args: started.set()
    updates = account.updates()
    async with asyncio.timeout(2):
        pending = asyncio.create_task(anext(updates))
        await started.wait()
        with pytest.raises(RuntimeError):
            await anext(account.updates())
        receive = backend.add_event_handler.call_args.args[0]
        for kw in [
            {"id": 77},
            {"sender_id": 41},
            {"out": False},
            {"via_bot_id": 1},
            {"via_business_bot_id": 1},
            {"fwd_from": 1},
            {"id": 78},
        ]:
            await receive(SimpleNamespace(message=telegram_message(**kw)))
        event = await pending
        assert event["transport"] == "mtproto"
        assert event["message"]["message_id"] == 78
        backend.disconnected.set_result(None)
        assert await anext(updates, None) is None
        backend.remove_event_handler.assert_called_once_with(receive)
    await account.close()
