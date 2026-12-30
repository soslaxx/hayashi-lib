"""Run with BOT_TOKEN and OWNER_ID in your environment."""

import os

from hayashi_lib import Client, Message, filters

app = Client(bot_token=os.environ["BOT_TOKEN"])
owner = int(os.environ["OWNER_ID"])


@app.on_message(filters.private, filters.command("ping", prefixes="."))
@app.on_business_message(filters.outgoing, filters.command("ping", prefixes="."))
async def ping(client: Client, message: Message) -> None:
    if message.sender_id == owner:
        await message.answer("pong!")


if __name__ == "__main__":
    app.run()
