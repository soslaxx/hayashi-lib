"""An owner-only private menu with an inline button."""

import os
from collections.abc import Awaitable, Callable

from hayashi_lib import CallbackQuery, Client, Event, Message, filters

app = Client(os.environ["BOT_TOKEN"])
owner = int(os.environ["OWNER_ID"])


@app.middleware
async def authorize(client: Client, event: Event, call_next: Callable[[], Awaitable[None]]) -> None:
    if isinstance(event, Message | CallbackQuery) and event.sender_id == owner:
        await call_next()


@app.on_message(filters.private, filters.command("start"))
async def panel(client: Client, message: Message) -> None:
    await message.answer(
        "hayashi", reply_markup={"inline_keyboard": [[{"text": "Ping", "callback_data": "ping"}]]}
    )


@app.on_callback_query()
async def ping(client: Client, query: CallbackQuery) -> None:
    await query.answer("pong!" if query.data == "ping" else "Unknown action")


if __name__ == "__main__":
    app.run()
