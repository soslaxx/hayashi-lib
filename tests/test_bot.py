"""HTTP integration with an in-process server, never Telegram credentials."""

import asyncio
import json
from contextlib import aclosing

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from hayashi_lib import (
    BotAPITransport,
    BusinessAccount,
    Client,
    ConnectionInvalid,
    FileTooLarge,
    MemoryStorage,
    MessageEditUnavailable,
    PermissionDenied,
    RetryAfter,
    TelegramError,
    TransportError,
    Upload,
    bot,
)


@pytest.fixture
async def api(monkeypatch):
    calls = []
    replies = []

    async def endpoint(request):
        if request.content_type.startswith("multipart"):
            data = dict(await request.post())
            for key, value in data.items():
                if isinstance(value, web.FileField):
                    data[key] = (value.filename, value.file.read())
        elif request.method == "POST":
            data = await request.json()
        else:
            data = {}
        calls.append((request.path, data))
        response = replies.pop(0)
        if isinstance(response, web.Response):
            return response
        return web.json_response({"ok": True, "result": response})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", endpoint)
    async with TestServer(app) as srv:
        monkeypatch.setattr(bot, "_API", str(srv.make_url("/")).rstrip("/"))
        yield calls, replies


async def test_multipart_and_redirects(api):
    calls, replies = api
    replies.extend(
        [
            {"id": 42},
            {"message_id": 1},
            {"message_id": 2},
            {"message_id": 3},
            web.Response(status=302, headers={"Location": "/unexpected"}),
        ]
    )
    async with Client(bot_token="test") as client:
        assert await client.call("getMe", unnecessary=None) == {"id": 42}
        await client.send_photo(9, b"photo", "林", reply_markup={"inline_keyboard": []})
        await client.send_file(9, Upload(b"text", "readme.txt"))
        await client.send_file(9, b"raw")
        with pytest.raises(TransportError):
            await client.call("getMe")
    assert len(calls) == 5
    assert calls[0] == ("/bottest/getMe", {})
    assert calls[1][1]["photo"] == ("photo.png", b"photo")
    assert calls[1][1]["caption"] == "林"
    assert json.loads(calls[1][1]["reply_markup"]) == {"inline_keyboard": []}
    assert calls[2][1]["document"] == ("readme.txt", b"text")
    assert calls[3][1]["document"] == ("document", b"raw")


@pytest.mark.parametrize(
    ("method", "field", "kind", "right"),
    [
        ("setBusinessAccountProfilePhoto", "photo", "static", "can_edit_profile_photo"),
        ("postStory", "content", "photo", "can_manage_stories"),
        ("editStory", "content", "photo", "can_manage_stories"),
    ],
)
async def test_business_upload_over_http(api, method, field, kind, right):
    calls, replies = api
    replies.extend(
        [
            {"id": "abc", "user": {"id": 9}, "is_enabled": True, "rights": {right: True}},
            {"id": 100},
        ]
    )
    async with Client(bot_token="test") as client:
        account = BusinessAccount(client, "abc", 9)
        params = {field: {"type": kind, "photo": Upload(b"image", "img.jpg")}}
        if method == "postStory":
            params["active_period"] = 86400
        elif method == "editStory":
            params["story_id"] = 100
        assert await account.perform(method, **params) == {"id": 100}
    assert calls[0] == ("/bottest/getBusinessConnection", {"business_connection_id": "abc"})
    path, fields = calls[1]
    assert path == f"/bottest/{method}"
    assert fields["business_connection_id"] == "abc"
    obj = json.loads(fields[field])
    assert obj["type"] == kind and obj["photo"].startswith("attach://")
    assert fields[obj["photo"].removeprefix("attach://")] == ("img.jpg", b"image")


async def test_download_size_and_path_checks(api):
    calls, replies = api
    info = {"file_path": "documents/example.py"}
    replies.extend(
        [
            info,
            web.Response(body=b"1234"),
            info,
            web.Response(body=b"12345"),
            {"file_size": 9},
            {"file_path": "../danger"},
            info,
            web.Response(status=404),
        ]
    )
    async with Client(bot_token="test") as client:
        assert await client.download("id", 4) == b"1234"
        assert calls[1][0] == "/file/bottest/documents/example.py"
        for _ in range(2):
            with pytest.raises(FileTooLarge):
                await client.download("id", 4)
        with pytest.raises(TransportError):
            await client.download("id", 4)
        with pytest.raises(TelegramError):
            await client.download("id", 4)
        with pytest.raises(ValueError):
            await client.download("id", 0)


def fail(code, description="sensitive", wait=2):
    return web.json_response(
        {
            "ok": False,
            "error_code": code,
            "description": description,
            "parameters": {"retry_after": wait},
        },
        status=code,
    )


async def test_errors_hide_secrets_and_avoid_retries(api):
    calls, replies = api
    cases = [
        (fail(429), RetryAfter, "sendMessage"),
        (fail(400, "BUSINESS_CONNECTION_INVALID"), ConnectionInvalid, "getBusinessConnection"),
        (fail(403), PermissionDenied, "sendMessage"),
        (fail(500), TransportError, "sendMessage"),
        (fail(400), MessageEditUnavailable, "editMessageText"),
        (fail(401), TelegramError, "getMe"),
        (web.json_response([]), TransportError, "getMe"),
    ]
    async with Client(transport=BotAPITransport("sensitive", max_wait=0)) as client:
        for response, error, method in cases:
            replies.append(response)
            with pytest.raises(error) as caught:
                await client.call(method)
            assert "sensitive" not in repr(caught.value)
    assert len(calls) == len(cases)


async def test_retries_and_cursor(api, monkeypatch):
    calls, replies = api
    storage = MemoryStorage()
    stream = BotAPITransport("test", storage=storage, allowed_updates=("message",))
    waits = []

    async def wait(seconds):
        if seconds >= 1:
            waits.append(seconds)

    monkeypatch.setattr(stream, "_wait", wait)
    replies.extend([fail(429), fail(503), [{"update_id": 5}, {"update_id": 6}], [{"update_id": 7}]])
    async with aclosing(stream.updates()) as updates:
        assert await anext(updates) == {"update_id": 5}
        assert waits == [2, 1]
        assert await storage.get("offset") is None
        with pytest.raises(RuntimeError):
            await anext(stream.updates())
        assert (await anext(updates))["update_id"] == 6
        assert await storage.get("offset") == 6
        assert (await anext(updates))["update_id"] == 7
    assert calls[-1][1] == {"offset": 7, "timeout": 30, "allowed_updates": ["message"]}
    assert await storage.get("offset") == 7
    await stream.close()
    with pytest.raises(TransportError):
        await stream.call("getMe")


async def test_shutdown_interrupts_backoff(api, monkeypatch):
    _, replies = api
    replies.append(fail(500))
    stream = BotAPITransport("test")
    backoff = asyncio.Event()
    original_wait = stream._wait

    async def signal(seconds):
        if seconds >= 1:
            backoff.set()
        await original_wait(seconds)

    monkeypatch.setattr(stream, "_wait", signal)
    task = asyncio.create_task(anext(stream.updates(), "done"))
    async with asyncio.timeout(2):
        await backoff.wait()
        await stream.close()
        assert await task == "done"


async def test_bad_arguments():
    for kwargs in ({"bot_token": "bad/path"}, {"bot_token": "x", "poll_timeout": 0}):
        with pytest.raises(ValueError):
            BotAPITransport(**kwargs)
    with pytest.raises(ValueError):
        Upload(b"x", "../file")
    async with Client("x") as client:
        with pytest.raises(ValueError):
            await client.call("../method")
