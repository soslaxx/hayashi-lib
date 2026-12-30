"""Owner-bound methods for the Telegram Bot API's BusinessBotRights."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .bot import Upload
from .client import Client
from .contracts import Payload
from .errors import CapabilityUnavailable, PermissionDenied
from .models import _fetch_connection

_CHAT_ACTIONS = frozenset(
    {
        "sendMessage",
        "sendPhoto",
        "sendLivePhoto",
        "sendAudio",
        "sendDocument",
        "sendVideo",
        "sendAnimation",
        "sendVoice",
        "sendVideoNote",
        "sendPaidMedia",
        "sendMediaGroup",
        "sendLocation",
        "sendVenue",
        "sendContact",
        "sendPoll",
        "sendChecklist",
        "sendDice",
        "sendChatAction",
        "sendSticker",
        "sendRichMessage",
        "sendGame",
        "pinChatMessage",
        "unpinChatMessage",
        "editMessageText",
        "editMessageCaption",
        "editMessageMedia",
        "editMessageLiveLocation",
        "stopMessageLiveLocation",
        "editMessageChecklist",
        "editMessageReplyMarkup",
        "stopPoll",
    }
)

# Explicit allowlist. A future Telegram method must never inherit an unrelated grant.
_RIGHTS = {
    **dict.fromkeys(_CHAT_ACTIONS, "can_reply"),
    "readBusinessMessage": "can_read_messages",
    "deleteBusinessMessages": "can_delete_all_messages",
    "setBusinessAccountName": "can_edit_name",
    "setBusinessAccountUsername": "can_edit_username",
    "setBusinessAccountBio": "can_edit_bio",
    "setBusinessAccountProfilePhoto": "can_edit_profile_photo",
    "removeBusinessAccountProfilePhoto": "can_edit_profile_photo",
    "setBusinessAccountGiftSettings": "can_change_gift_settings",
    "getBusinessAccountStarBalance": "can_view_gifts_and_stars",
    "getBusinessAccountGifts": "can_view_gifts_and_stars",
    "transferBusinessAccountStars": "can_transfer_stars",
    "convertGiftToStars": "can_convert_gifts_to_stars",
    "deleteBusinessAccountGift": "can_convert_gifts_to_stars",
    "upgradeGift": "can_transfer_and_upgrade_gifts",
    "transferGift": "can_transfer_and_upgrade_gifts",
    "postStory": "can_manage_stories",
    "editStory": "can_manage_stories",
    "deleteStory": "can_manage_stories",
    "repostStory": "can_manage_stories",
}


def _attachments(params: Payload) -> Payload:
    """Lift nested uploads into distinct multipart fields without mutating caller data."""
    files: Payload = {}

    def encode(value: Any) -> Any:
        if isinstance(value, Upload):
            name = f"upload_{len(files)}"
            while name in params or name in files:
                name += "_"
            files[name] = value
            return f"attach://{name}"
        if isinstance(value, dict):
            return {k: encode(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [encode(item) for item in value]
        return value

    fields = {k: v if isinstance(v, Upload) else encode(v) for k, v in params.items()}
    return fields | files


@dataclass(frozen=True, slots=True)
class BusinessAccount:
    """Bind a connected bot to an independently authenticated Telegram owner."""

    client: Client = field(repr=False)
    connection_id: str = field(repr=False)
    owner_id: int

    def __post_init__(self) -> None:
        if type(self.owner_id) is not int or self.owner_id <= 0:
            raise ValueError("Expected a positive owner ID")
        if not isinstance(self.connection_id, str) or not self.connection_id.strip():
            raise ValueError("Expected a business connection ID")

    async def perform(self, method: str, **params: Any) -> Any:
        """Check current ownership and rights, invoke one Bot API method and return its result.

        Nested Upload objects become multipart attachments. For repostStory supply
        source_account with the source owner's authorization on this same client.
        The application must authenticate the caller and confirm sensitive changes.
        """
        right = _RIGHTS.get(method)
        if right is None:
            raise CapabilityUnavailable("Unsupported connected-account operation")
        if "business_connection_id" in params or "inline_message_id" in params:
            raise PermissionDenied("Business account routing cannot be overridden")
        if method in _CHAT_ACTIONS or method == "readBusinessMessage":
            chat = params.get("chat_id")
            if type(chat) is not int or chat <= 0:
                raise PermissionDenied("A private chat ID is required")
        if method == "repostStory":
            source = params.pop("source_account", None)
            if (
                not isinstance(source, BusinessAccount)
                or source.client is not self.client
                or source.owner_id != params.get("from_chat_id")
            ):
                raise PermissionDenied("Expected the authorized source account")
            origin = await _fetch_connection(self.client, source.connection_id)
            origin.require("can_manage_stories", source.owner_id)

        conn = await _fetch_connection(self.client, self.connection_id)
        if method == "deleteBusinessMessages" and "can_delete_sent_messages" in conn.rights:
            # Only Telegram can check authorship for an arbitrary list of message IDs.
            right = "can_delete_sent_messages"
        conn.require(right, self.owner_id)
        if method in {"transferGift", "upgradeGift"}:
            stars = params.get("star_count", 0)
            if type(stars) is not int or stars < 0:
                raise ValueError("Expected a non-negative integer star_count")
            if stars:
                conn.require("can_transfer_stars", self.owner_id)
        return await self.client.call(
            method, business_connection_id=self.connection_id, **_attachments(params)
        )
