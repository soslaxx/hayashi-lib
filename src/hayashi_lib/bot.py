"""Asynchronous Bot API client. No automatic retry of ambiguous writes."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from .contracts import MemoryStorage, Payload, Storage
from .errors import (
    ConnectionInvalid,
    FileTooLarge,
    MessageEditUnavailable,
    PermissionDenied,
    RetryAfter,
    TelegramError,
    TransportError,
)

_API = "https://api.telegram.org"
DOWNLOAD_LIMIT = 20 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Upload:
    """An explicit multipart upload. Strings are Telegram file IDs or URLs."""

    data: bytes = field(repr=False)
    filename: str = "file.bin"

    def __post_init__(self) -> None:
        if not self.filename or re.search(r'[/\\\x00-\x1f"]', self.filename):
            raise ValueError("Expected a file name without a path")


def _multipart(params: Payload) -> aiohttp.FormData:
    form = aiohttp.FormData()
    for key, value in params.items():
        if isinstance(value, Upload):
            form.add_field(key, value.data, filename=value.filename)
        elif isinstance(value, bytes):
            form.add_field(key, value, filename=key)
        else:
            form.add_field(key, value if isinstance(value, str) else json.dumps(value))
    return form


def _result(method: str, data: Payload, status: int) -> Any:
    if data.get("ok") is True and "result" in data and status == 200:
        return data["result"]
    code = data.get("error_code", status)
    description = str(data.get("description", "")).lower()
    if code == 429:
        raise RetryAfter(max(1, int(data.get("parameters", {}).get("retry_after", 1))))
    if code >= 500 or status >= 500:
        raise TransportError("Telegram service unavailable")
    if (
        "business_connection_invalid" in description
        or "business connection not found" in description
    ):
        raise ConnectionInvalid("Telegram rejected the business connection")
    if code == 403 or "not enough rights" in description:
        raise PermissionDenied("Telegram denied this operation")
    if method.startswith("editMessage") and code == 400:
        raise MessageEditUnavailable("Telegram declined the edit")
    raise TelegramError(method, code)


class BotAPITransport:
    """Bot API via aiohttp. Create one transport per bot and polling consumer."""

    def __init__(
        self,
        bot_token: str,
        *,
        storage: Storage | None = None,
        requests_per_second: float = 25.0,
        max_wait: int = 30,
        poll_timeout: int = 30,
        allowed_updates: tuple[str, ...] = (),
    ):
        if not re.fullmatch(r"[a-zA-Z0-9_:-]+", bot_token):
            raise ValueError("Invalid bot token characters")
        if not 0 < requests_per_second <= 1000 or not 1 <= poll_timeout <= 50 or max_wait < 0:
            raise ValueError("Invalid transport limits")
        self._token = bot_token
        self._storage = storage if storage is not None else MemoryStorage()
        self._interval = 1 / requests_per_second
        self._next_request = 0.0
        self._gate = asyncio.Lock()
        self._max_wait = max_wait
        self._timeout = poll_timeout
        self._updates = allowed_updates
        self._client: aiohttp.ClientSession | None = None
        self._closed = asyncio.Event()
        self._polling = False

    def _http(self) -> aiohttp.ClientSession:
        if self._closed.is_set():
            raise TransportError("Transport closed")
        if self._client is None:
            self._client = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._timeout + 30, connect=10),
                cookie_jar=aiohttp.DummyCookieJar(),
            )
        return self._client

    async def _wait(self, seconds: float) -> None:
        if seconds > 0:
            try:
                await asyncio.wait_for(self._closed.wait(), seconds)
            except TimeoutError:
                return
            raise TransportError("Transport closed")

    async def _limit(self) -> None:
        async with self._gate:
            now = asyncio.get_running_loop().time
            await self._wait(self._next_request - now())
            self._next_request = now() + self._interval

    async def _post(self, method: str, payload: Payload) -> Any:
        url = f"{_API}/bot{self._token}/{method}"
        if any(isinstance(v, Upload | bytes) for v in payload.values()):
            request = self._http().post(url, data=_multipart(payload), allow_redirects=False)
        else:
            request = self._http().post(url, json=payload, allow_redirects=False)
        try:
            async with request as response:
                data = await response.json(content_type=None)
                if not isinstance(data, dict):
                    raise TransportError("Expected a Bot API object")
                return _result(method, data, response.status)
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError):
            raise TransportError("Bot API request failed") from None

    async def call(self, method: str, **params: Any) -> Any:
        """Return the raw result. Retry explicit flood responses within budget."""
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9]*", method):
            raise ValueError("Invalid Bot API method")
        payload = {key: value for key, value in params.items() if value is not None}
        budget = self._max_wait
        for attempt in range(3):
            await self._limit()
            try:
                return await self._post(method, payload)
            except RetryAfter as exc:
                if attempt == 2 or exc.seconds > budget:
                    raise
                budget -= exc.seconds
                await self._wait(exc.seconds)
        raise AssertionError("unreachable")

    async def updates(self) -> AsyncIterator[Payload]:
        """Long poll. Advance the cursor only when the consumer asks for more."""
        if self._polling:
            raise RuntimeError("Only one polling consumer is allowed")
        self._polling = True
        try:
            offset = await self._storage.get("offset")
            backoff = 1
            while not self._closed.is_set():
                try:
                    batch = await self.call(
                        "getUpdates",
                        offset=offset,
                        timeout=self._timeout,
                        allowed_updates=list(self._updates),
                    )
                except (TransportError, RetryAfter) as exc:
                    if self._closed.is_set():
                        return
                    delay = exc.seconds if isinstance(exc, RetryAfter) else backoff
                    try:
                        await self._wait(delay)
                    except TransportError:
                        return
                    backoff = min(backoff * 2, 60)
                    continue
                backoff = 1
                for update in batch:
                    yield update
                    offset = int(update["update_id"]) + 1
                    await self._storage.set("offset", offset)
                    if self._closed.is_set():
                        return
        finally:
            self._polling = False

    async def download(self, file_id: str, max_bytes: int = DOWNLOAD_LIMIT) -> bytes:
        """Download using getFile, bounding both declared and actual byte count."""
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        info = await self.call("getFile", file_id=file_id)
        if info.get("file_size", 0) > max_bytes:
            raise FileTooLarge("Declared file size exceeds limit")
        path = info.get("file_path", "")
        if not re.fullmatch(r"[\w./-]+", path) or ".." in path or path.startswith("/"):
            raise TransportError("Invalid Telegram file path")
        url = f"{_API}/file/bot{self._token}/{path}"
        received = bytearray()
        await self._limit()
        try:
            async with self._http().get(url, allow_redirects=False) as response:
                if response.status != 200:
                    raise TelegramError("download", response.status)
                async for chunk in response.content.iter_chunked(65536):
                    if len(received) + len(chunk) > max_bytes:
                        raise FileTooLarge("Downloaded file exceeds limit")
                    received.extend(chunk)
        except (aiohttp.ClientError, TimeoutError):
            raise TransportError("File download failed") from None
        return bytes(received)

    async def close(self) -> None:
        """Stop polling, wake backoffs and close the HTTP pool."""
        self._closed.set()
        if self._client is not None:
            await self._client.close()
