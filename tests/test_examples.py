"""Execute example handlers offline with deterministic API responses."""

import runpy
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from hayashi_lib import Client

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("filename", ["ping", "buttons", "README"])
async def test_quickstart(monkeypatch, filename):
    monkeypatch.setenv("BOT_TOKEN", "offline")
    monkeypatch.setenv("OWNER_ID", "100")
    if filename == "README":
        script = (
            (ROOT / "README.md").read_text(encoding="utf-8").split("```python")[1].split("```")[0]
        )
        scope = {"__name__": "test"}
        exec(compile(script, "README.md", "exec"), scope)
    else:
        scope = runpy.run_path(str(ROOT / "examples" / f"{filename}.py"))
    app = scope["app"]
    call = AsyncMock(return_value={})
    monkeypatch.setattr(Client, "call", call)
    update = {
        "message_id": 1,
        "from": {"id": 100},
        "chat": {"id": 100, "type": "private"},
        "text": ".ping",
    }
    if filename == "README":
        update["business_connection_id"] = "conn"
        call.side_effect = [
            {"id": "conn", "user": {"id": 100}, "is_enabled": True}
            | {"rights": {"can_reply": True}}
        ] * 2 + [{}]
        await app.dispatch({"business_message": update})
    else:
        if filename == "buttons":
            update["text"] = "/start"
        await app.dispatch({"message": update})
    assert call.await_args.args[0] == "sendMessage"
    if filename == "buttons":
        await app.dispatch({"callback_query": {"id": "a", "data": "ping", "from": {"id": 100}}})
        assert call.await_args.args[0] == "answerCallbackQuery"
    await app.close()


async def test_offline(capsys):
    module = runpy.run_path(str(ROOT / "examples" / "offline.py"))
    await module["main"]()
    assert capsys.readouterr().out == "hayashi\n"
