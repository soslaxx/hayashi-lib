"""Synchronous message predicates for use with @client.on_message."""

from collections.abc import Callable, Iterable

from .models import Message

Filter = Callable[[Message], bool]


def outgoing(message: Message) -> bool:
    """Account-authored updates, excluding forwards and bot-generated messages."""
    return message.out


def private(message: Message) -> bool:
    """Only direct chats."""
    return message.is_private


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
