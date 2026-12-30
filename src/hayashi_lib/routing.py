"""Routing without implicit elevation from Bot API to a user account."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from .contracts import Payload


class SeenMessages:
    """Bounded first-arrival deduplication scoped to a verified account and chat."""

    def __init__(self, capacity: int = 4096):
        self._seen: OrderedDict[tuple[int, int, int], None] = OrderedDict()
        self._capacity = capacity

    def duplicate(self, account: int, chat: int, message: int) -> bool:
        key = (account, chat, message)
        if key in self._seen:
            return True
        self._seen[key] = None
        if len(self._seen) > self._capacity:
            self._seen.popitem(last=False)
        return False


async def multiplex(*sources: AsyncIterator[Payload]) -> AsyncGenerator[Payload, None]:
    """One pending read per source. Never acknowledge a yielded update early."""
    tasks: dict[asyncio.Future[Payload], AsyncIterator[Payload]] = {}
    try:
        for source in sources:
            tasks[asyncio.ensure_future(anext(source))] = source
        while tasks:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            # Ordered traversal gives the Bot API priority on simultaneous arrivals.
            for task in tuple(tasks):
                if not task.done():
                    continue
                source = tasks.pop(task)
                try:
                    value = task.result()
                except StopAsyncIteration:
                    continue
                yield value
                tasks[asyncio.ensure_future(anext(source))] = source
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for source in sources:
            close: Any = getattr(source, "aclose", None)
            if close is not None:
                await close()
