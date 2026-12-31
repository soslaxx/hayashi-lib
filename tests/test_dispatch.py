"""Reproducible routing and permission tests with deterministic transports."""

import asyncio
import re
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from hayashi_lib import (
    BusinessConnection,
    CapabilityUnavailable,
    Client,
    ConnectionInvalid,
    DeletedMessages,
    Message,
    MessageEditUnavailable,
    PermissionDenied,
    SessionRequired,
    filters,
)
from hayashi_lib.routing import SeenMessages


def connected(owner=100, **kw):
    return {
        "id": str(owner),
        "user": {"id": owner},
        "is_enabled": True,
        "rights": {"can_reply": True},
        **kw,
    }


def message(mid=1, sender=100, chat=200, **kw):
    return {
        "message_id": mid,
        "chat": {"id": chat, "type": "private"},
        "from": {"id": sender},
        "text": ".ping arg",
        "date": int(time.time()),
        **kw,
    }


class Bot:
    def __init__(self, *events):
        self.events = events
        self.calls = []
        self.connections = {"100": connected(), "101": connected(101)}
        self.closed = False

    async def call(self, method, **kw):
        if method == "getBusinessConnection":
            await asyncio.sleep(0)
            return self.connections[kw["business_connection_id"]]
        self.calls.append((method, kw))
        if method == "getMe":
            return {"id": 88}
        return message(10, sender=88, text=kw.get("text", ""))

    async def download(self, file_id, max_bytes):
        return file_id.encode()[:max_bytes]

    async def updates(self):
        for event in self.events:
            yield event

    async def close(self):
        self.closed = True


async def test_connected_accounts_do_not_overlap():
    bot = Bot()
    app = Client(transport=bot)

    @app.on_business_message(filters.outgoing, filters.private, filters.command("ping", [".", "!"]))
    async def ping(client, msg):
        assert msg.args == "arg"
        assert msg.raw_text == ".ping arg"
        assert str(msg.sender_id) == msg.business_connection_id
        response = await msg.reply(f"hello {msg.sender_id}")
        assert response.text == f"hello {msg.sender_id}"

    values = [
        message(sender=100, business_connection_id="100"),
        message(sender=101, business_connection_id="101"),
        message(sender=101, business_connection_id="100"),
        message(2, sender_business_bot={"id": 88}, business_connection_id="100"),
        message(3, forward_origin={"type": "user"}, business_connection_id="100"),
        message(4, via_bot={"id": 88}, business_connection_id="100"),
        message(5, text=".pingme", business_connection_id="100"),
        message(6, text="", business_connection_id="100"),
        message(7),
    ]
    await asyncio.gather(*(app.dispatch({"business_message": value}) for value in values))
    assert len(bot.calls) == 2
    for method, params in bot.calls:
        assert method == "sendMessage"
        assert params["reply_parameters"]["message_id"] == 1
        assert params["text"] == "hello " + params["business_connection_id"]


async def test_changed_rights_and_owner():
    bot = Bot()
    app = Client(transport=bot)
    conn = await app.get_business_connection("100")
    assert conn.can_reply
    msg = Message(app, message(), conn)
    await msg.respond("pong")
    await msg.edit("edited")
    await app.send_message(200, "ok", business_connection_id=conn.id)
    with pytest.raises(PermissionDenied):
        await app.send_message(-100, "bad", business_connection_id=conn.id)
    bot.connections["100"] = connected(rights={})
    with pytest.raises(PermissionDenied):
        await msg.answer("no")
    bot.connections["100"] = connected(is_enabled=False)
    with pytest.raises(ConnectionInvalid):
        await msg.edit("no")
    bot.connections["100"] = connected(101, id="100")
    with pytest.raises(ConnectionInvalid):
        await msg.reply("no")
    bot.connections["100"] = connected(101)
    with pytest.raises(ConnectionInvalid):
        await app.get_business_connection("100")
    assert len(bot.calls) == 3
    with pytest.raises(ConnectionInvalid):
        BusinessConnection.parse({"id": "100", "user": {}})


async def test_media_adapters_keep_connection_and_reply_scope():
    bot = Bot()
    app = Client(transport=bot)
    msg = Message(app, message(sender=200), await app.get_business_connection("100"))
    await msg.reply_photo(b"photo", "caption")
    await msg.reply_video("id")
    await msg.reply_voice("id")
    await msg.reply_video_note("id")
    await msg.reply_dice()
    assert [method for method, _ in bot.calls] == [
        "sendPhoto",
        "sendVideo",
        "sendVoice",
        "sendVideoNote",
        "sendDice",
    ]
    for _, sent in bot.calls:
        assert sent["chat_id"] == 200 and sent["business_connection_id"] == "100"
        assert sent["reply_parameters"]["message_id"] == 1
    with pytest.raises(PermissionDenied):
        await msg.mark_read()
    bot.connections["100"] = connected(rights={"can_read_messages": True})
    await msg.mark_read()
    assert bot.calls[-1][0] == "readBusinessMessage"
    with pytest.raises(PermissionDenied):
        await msg.reply_photo("x", business_connection_id="101")


async def test_media_replies_and_deletion():
    bot = Bot()
    app = Client(transport=bot)
    conn = await app.get_business_connection("100")
    msg = Message(
        app, message(date=0, document={"file_id": "document"}, reply_to_message=message(7)), conn
    )
    with pytest.raises(MessageEditUnavailable):
        await msg.edit("late")
    with pytest.raises(PermissionDenied):
        await msg.delete()
    with pytest.raises(PermissionDenied):
        await msg.reply("x", business_connection_id="101")
    assert await msg.download_media(3) == b"doc"
    assert (await msg.get_reply_message()).id == 7
    assert (await msg.get_reply_message()).connection == conn
    bot.connections["100"] = connected(rights={"can_delete_all_messages": True})
    await msg.delete()
    assert bot.calls[-1] == (
        "deleteBusinessMessages",
        {"message_ids": [1], "business_connection_id": "100"},
    )
    own = Message(app, message(sender_business_bot={"id": 88}), conn)
    bot.connections["100"] = connected(rights={"can_delete_sent_messages": True})
    await own.delete()
    direct = Message(app, message())
    await direct.delete()
    assert bot.calls[-1][0] == "deleteMessage"
    assert await direct.get_reply_message() is None
    with pytest.raises(CapabilityUnavailable):
        await direct.download_media()


async def test_middleware_callbacks_and_raw_events():
    bot = Bot(
        {"update_id": 1, "message": message(sender=3)},
        {"message": message()},
        {"callback_query": {"data": "active", "from": {"id": 100}, "id": "a"}},
        {"business_connection": connected()},
        {"edited_business_message": message(business_connection_id="100")},
        {"deleted_business_messages": {"message_ids": [3]}},
        {"unknown": {}},
    )
    app = Client(transport=bot)
    observed = []

    @app.middleware
    async def access(client, event, call_next):
        if getattr(event, "sender_id", 100) == 100:
            await call_next()

    @app.on_message(filters.command("ping", "."))
    async def ping(client, msg):
        await msg.answer("pong")

    @app.on_callback_query()
    async def click(client, query):
        assert query.data == "active"
        await query.answer("OK", show_alert=True)

    @app.on_event("business_connection")
    @app.on_event("edited_business_message")
    @app.on_event("deleted_business_messages")
    async def raw(client, payload):
        observed.append(payload)

    await app.start()
    assert bot.closed
    assert [item[0] for item in bot.calls] == ["sendMessage", "answerCallbackQuery"]
    assert bot.calls[-1][1]["show_alert"]
    assert len(observed) == 3


async def test_typed_edited_and_deleted_events():
    bot = Bot()
    app = Client(transport=bot)
    seen = []

    @app.on_edited_message(filters.text(".ping"))
    async def edited_direct(client, msg):
        seen.append(("direct", msg.id, msg.edited, msg.text))

    @app.on_edited_business_message(filters.business, filters.chat(200))
    async def edited_business(client, msg):
        seen.append(("business", msg.id, msg.edited, msg.business_connection_id))

    @app.on_deleted_business_messages()
    async def deleted(client, event):
        assert isinstance(event, DeletedMessages)
        seen.append(
            (
                "deleted",
                event.chat_id,
                event.message_ids,
                event.deleted_ids,
                event.business_connection_id,
            )
        )

    await app.dispatch({"edited_message": message(1)})
    await app.dispatch({"edited_business_message": message(2, business_connection_id="100")})
    await app.dispatch(
        {
            "deleted_business_messages": {
                "business_connection_id": "100",
                "chat": {"id": 200, "type": "private"},
                "message_ids": [2, 3],
            }
        }
    )
    await app.dispatch(
        {
            "deleted_business_messages": {
                "business_connection_id": "100",
                "chat": {"id": -100, "type": "supergroup"},
                "message_ids": [4],
            }
        }
    )
    assert seen == [
        ("direct", 1, True, ".ping arg"),
        ("business", 2, True, "100"),
        ("deleted", 200, (2, 3), (2, 3), "100"),
    ]


async def test_filters_and_client_message_helpers():
    bot = Bot()
    app = Client(transport=bot)
    conn = await app.get_business_connection("100")
    msg = Message(app, message(text="Hello World", sender=100, chat=200), conn)
    direct = Message(app, message(text="hello there", sender=101, chat=201))
    assert filters.incoming(direct) and not filters.incoming(msg)
    assert filters.business(msg) and not filters.business(direct)
    assert filters.text("World")(msg) and not filters.text("world")(msg)
    assert filters.text("world", case_sensitive=False)(msg)
    assert filters.regex(r"hello\s+world", re.IGNORECASE)(msg)
    assert filters.regex(re.compile("^hello"))(direct)
    assert filters.chat(200)(msg) and not filters.chat(201)(msg)
    assert filters.sender(100)(msg) and not filters.sender(101)(msg)
    for bad in (
        lambda: filters.text(""),
        lambda: filters.regex(1),
        lambda: filters.chat(),
        lambda: filters.chat(True),
        lambda: filters.sender("1"),
    ):
        with pytest.raises((ValueError, TypeError)):
            bad()
    await app.edit_message(200, 1, "new", business_connection_id=conn.id)
    assert bot.calls[-1] == (
        "editMessageText",
        {"chat_id": 200, "message_id": 1, "text": "new", "business_connection_id": "100"},
    )
    bot.connections["100"] = connected(rights={"can_reply": True, "can_delete_all_messages": True})
    await app.delete_message(200, 1, business_connection_id=conn.id)
    assert bot.calls[-1] == (
        "deleteBusinessMessages",
        {"business_connection_id": "100", "message_ids": [1]},
    )
    await app.delete_message(200, 1)
    assert bot.calls[-1] == ("deleteMessage", {"chat_id": 200, "message_id": 1})
    bot.connections["100"] = connected(rights={})
    with pytest.raises(PermissionDenied):
        await app.edit_message(200, 1, "no", business_connection_id=conn.id)
    with pytest.raises(PermissionDenied):
        await app.delete_message(200, 1, business_connection_id=conn.id)
    with pytest.raises(PermissionDenied):
        await app.delete_message(-100, 1, business_connection_id=conn.id)
    assert await app.get_me() == {"id": 88}


async def test_cannot_invoke_continuation_twice():
    app = Client(transport=Bot())

    @app.middleware
    async def duplicate(client, event, call_next):
        await call_next()
        await call_next()

    app.on_message()(AsyncMock())
    with pytest.raises(RuntimeError):
        await app.dispatch({"message": message()})


def session(*events):
    async def updates():
        for event in events:
            yield {"transport": "mtproto", "message": event}

    return SimpleNamespace(
        owner_id=100,
        updates=updates,
        close=AsyncMock(),
        send_message=AsyncMock(return_value=4),
        create_channel=AsyncMock(return_value=-1001),
        history=AsyncMock(return_value=[]),
    )


async def test_hybrid_explicit_session_scopes():
    with pytest.raises(SessionRequired):
        await Client(transport=Bot()).create_channel("test")
    account = session(message())
    app = Client(session=account, grants={"create_channel", "history"}, session_chats={200})
    assert app.capabilities.can_create_channel
    assert not app.capabilities.can_send_as_user
    with pytest.raises(PermissionDenied):
        await anext(app.updates())
    with pytest.raises(PermissionDenied):
        await app.send_as_user(200, "test")
    with pytest.raises(CapabilityUnavailable):
        await app.send_message(200, "test")
    assert await app.history(200) == []
    with pytest.raises(PermissionDenied):
        await app.history(201)
    assert await app.create_channel("test") == -1001


async def test_hybrid_duplicate_is_handled_once():
    bot = Bot({"business_message": message(business_connection_id="100")})
    account = session(message(), message(2, chat=201), message(3), message(4, sender=3))
    app = Client(
        transport=bot, session=account, grants={"updates", "send_message"}, session_chats={200}
    )
    ids = []

    @app.on_business_message(filters.outgoing)
    @app.on_message(filters.outgoing)
    async def command(client, msg):
        ids.append(msg.id)
        await msg.reply("pong")

    await app.start()
    assert sorted(ids) == [1, 3]
    assert account.send_message.await_count + len(bot.calls) == 2
    account.close.assert_awaited_once()


def test_configuration_errors_and_bounded_cache():
    with pytest.raises(ValueError):
        Client()
    with pytest.raises(ValueError):
        Client("test", transport=Bot())
    with pytest.raises(ValueError):
        filters.command("bad name")
    cache = SeenMessages(capacity=1)
    assert not cache.duplicate(1, 2, 3)
    assert cache.duplicate(1, 2, 3)
    assert not cache.duplicate(2, 2, 3)
    assert not cache.duplicate(1, 2, 3)
