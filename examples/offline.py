"""No account, network access or credentials required."""

import asyncio

from hayashi_lib import Client, Message, filters


async def main() -> None:
    async with Client(bot_token="offline") as client:

        @client.on_message(filters.command("echo", "."))
        async def echo(app: Client, message: Message) -> None:
            print(message.args)

        await client.dispatch(
            {
                "message": {
                    "message_id": 1,
                    "from": {"id": 17},
                    "chat": {"type": "private", "id": 17},
                    "text": ".echo hayashi",
                }
            }
        )


if __name__ == "__main__":
    asyncio.run(main())
