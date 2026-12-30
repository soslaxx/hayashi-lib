"""Errors deliberately exclude request URLs, tokens, message bodies and raw RPC text."""


class HayashiError(Exception):
    """Base for Telegram, transport and policy errors."""


class TransportError(HayashiError):
    """Transport failure, possibly after the server processed a request."""


class TelegramError(HayashiError):
    """Telegram rejected a Bot API call. Inspect code and method for details."""

    def __init__(self, method: str, code: int):
        self.method = method
        self.code = code
        super().__init__(f"Telegram rejected {method} ({code})")


class RetryAfter(HayashiError):
    """A server-imposed wait exceeded the configured retry budget."""

    def __init__(self, seconds: int):
        self.seconds = seconds
        super().__init__(f"Retry in {seconds} seconds")


class CapabilityUnavailable(HayashiError):
    """The selected transport cannot perform this operation."""


class SessionRequired(CapabilityUnavailable):
    """The operation requires an authorized MTProto session."""


class PermissionDenied(CapabilityUnavailable):
    """Missing grant, access right or owner mismatch."""


class ConnectionInvalid(CapabilityUnavailable):
    """Unknown, disabled or revoked connection."""


class MessageEditUnavailable(CapabilityUnavailable):
    """The target message cannot be edited."""


class FileTooLarge(CapabilityUnavailable):
    """The requested file exceeds the download limit."""
