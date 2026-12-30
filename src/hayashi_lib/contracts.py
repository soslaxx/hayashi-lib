"""Extension points for transports and long-poll cursors."""

from collections.abc import AsyncIterator
from typing import Any, Protocol

Payload = dict[str, Any]


class Storage(Protocol):
    """Persist the next Bot API update ID. Use a distinct namespace per bot."""

    async def get(self, key: str) -> int | None: ...
    async def set(self, key: str, value: int) -> None: ...


class MemoryStorage:
    """Process-local cursors, cleared on restart."""

    def __init__(self) -> None:
        self._data: dict[str, int] = {}

    async def get(self, key: str) -> int | None:
        return self._data.get(key)

    async def set(self, key: str, value: int) -> None:
        self._data[key] = value


class Transport(Protocol):
    """Trusted Bot API provider. Do not expose this protocol to modules."""

    async def call(self, method: str, **params: Any) -> Any: ...
    def updates(self) -> AsyncIterator[Payload]: ...
    async def download(self, file_id: str, max_bytes: int) -> bytes: ...
    async def close(self) -> None: ...
