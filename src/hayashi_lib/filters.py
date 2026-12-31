"""Synchronous message predicates for use with @client.on_message."""

import re
from collections.abc import Callable, Iterable

from .models import Message

Filter = Callable[[Message], bool]


def outgoing(message: Message) -> bool:
    """Account-authored updates, excluding forwards and bot-generated messages."""
    return message.out


def incoming(message: Message) -> bool:
    """Updates not authored by the connected account or session owner."""
    return not message.out


def private(message: Message) -> bool:
    """Only direct chats."""
    return message.is_private


def business(message: Message) -> bool:
    """Only messages delivered through a connected business account."""
    return message.connection is not None


def command(name: str, prefixes: str | Iterable[str] = "/") -> Filter:
    """Match an exact case-insensitive command token. A string is one prefix."""
    values = (prefixes,) if isinstance(prefixes, str) else tuple(prefixes)
    if not name or not values or not all(values) or any(c.isspace() for c in name):
        raise ValueError("An unbroken command name and non-empty prefix are required")
    accepted = {(prefix + name).casefold() for prefix in values}

    def matches(message: Message) -> bool:
        tokens = message.text.split(maxsplit=1)
        return bool(tokens and tokens[0].casefold() in accepted)

    return matches


def text(fragment: str, *, case_sensitive: bool = True) -> Filter:
    """Match a non-empty substring in the message text or caption."""
    if not isinstance(fragment, str) or not fragment:
        raise ValueError("A non-empty text fragment is required")
    needle = fragment if case_sensitive else fragment.casefold()

    def matches(message: Message) -> bool:
        value = message.text if case_sensitive else message.text.casefold()
        return needle in value

    return matches


def regex(pattern: str | re.Pattern[str], flags: int = 0) -> Filter:
    """Match a regular expression search against the message text or caption."""
    if isinstance(pattern, str):
        compiled = re.compile(pattern, flags)
    elif isinstance(pattern, re.Pattern):
        compiled = re.compile(pattern.pattern, pattern.flags | flags) if flags else pattern
    else:
        raise TypeError("Expected a regular expression string or compiled pattern")

    def matches(message: Message) -> bool:
        return bool(compiled.search(message.text))

    return matches


def _identifiers(values: tuple[int, ...], label: str) -> frozenset[int]:
    if not values or any(type(value) is not int for value in values):
        raise ValueError(f"Expected one or more integer {label} IDs")
    return frozenset(values)


def chat(*chat_ids: int) -> Filter:
    """Match one of the given chat IDs."""
    accepted = _identifiers(chat_ids, "chat")

    def matches(message: Message) -> bool:
        return message.chat_id in accepted

    return matches


def sender(*sender_ids: int) -> Filter:
    """Match one of the given sender IDs."""
    accepted = _identifiers(sender_ids, "sender")

    def matches(message: Message) -> bool:
        return message.sender_id in accepted

    return matches
