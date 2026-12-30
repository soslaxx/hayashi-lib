"""Exercise the business policy through a Client with an isolated Bot API transport."""

from unittest.mock import AsyncMock, call

import pytest

from hayashi_lib import (
    BusinessAccount,
    CapabilityUnavailable,
    Client,
    ConnectionInvalid,
    PermissionDenied,
    Upload,
)


def connection(*rights, **overrides):
    return {
        "id": "abc",
        "user": {"id": 101},
        "is_enabled": True,
        "rights": dict.fromkeys(rights, True),
        **overrides,
    }


@pytest.fixture
def account():
    return BusinessAccount(Client(transport=AsyncMock()), "abc", 101)


@pytest.mark.parametrize(
    ("method", "right", "params"),
    [
        ("sendMessage", "can_reply", {"chat_id": 88, "text": "test"}),
        ("editMessageText", "can_reply", {"chat_id": 88, "message_id": 1, "text": "test"}),
        ("readBusinessMessage", "can_read_messages", {"chat_id": 88, "message_id": 2}),
        ("deleteBusinessMessages", "can_delete_sent_messages", {"message_ids": [1]}),
        ("deleteBusinessMessages", "can_delete_all_messages", {"message_ids": [2]}),
        ("setBusinessAccountName", "can_edit_name", {"first_name": "Hayashi"}),
        ("setBusinessAccountUsername", "can_edit_username", {"username": "demo_name"}),
        ("setBusinessAccountBio", "can_edit_bio", {"bio": ""}),
        ("removeBusinessAccountProfilePhoto", "can_edit_profile_photo", {"is_public": True}),
        (
            "setBusinessAccountGiftSettings",
            "can_change_gift_settings",
            {"show_gift_button": True, "accepted_gift_types": {}},
        ),
        ("getBusinessAccountGifts", "can_view_gifts_and_stars", {"limit": 1}),
        ("getBusinessAccountStarBalance", "can_view_gifts_and_stars", {}),
        ("transferBusinessAccountStars", "can_transfer_stars", {"star_count": 1}),
        ("convertGiftToStars", "can_convert_gifts_to_stars", {"owned_gift_id": "id"}),
        ("deleteBusinessAccountGift", "can_convert_gifts_to_stars", {"owned_gift_id": "id"}),
        ("deleteStory", "can_manage_stories", {"story_id": 1}),
    ],
)
async def test_grant_and_revoke(account, method, right, params):
    request = account.client._bot.call
    result = {"server": "result"}
    request.side_effect = [connection(right), result, connection(rights={right: 1})]
    assert await account.perform(method, **params) is result
    with pytest.raises(PermissionDenied):
        await account.perform(method, **params)
    refresh = call("getBusinessConnection", business_connection_id="abc")
    assert request.await_args_list == [
        refresh,
        call(method, business_connection_id="abc", **params),
        refresh,
    ]


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        connection(user=None),
        connection(id="other"),
        connection(rights="True"),
        connection(user={"id": 102}),
        connection(is_enabled=False),
    ],
)
async def test_invalid_connection(account, invalid):
    request = account.client._bot.call
    request.return_value = invalid
    with pytest.raises(ConnectionInvalid):
        await account.perform("getBusinessAccountGifts")
    request.assert_awaited_once()


@pytest.mark.parametrize("method", ["transferGift", "upgradeGift"])
async def test_paid_gifts_require_two_grants(account, method):
    request = account.client._bot.call
    grant = "can_transfer_and_upgrade_gifts"
    request.return_value = connection(grant)
    args = {"owned_gift_id": "id"}
    if method == "transferGift":
        args["new_owner_chat_id"] = 222
    with pytest.raises(PermissionDenied):
        await account.perform(method, **args, star_count=1)
    for invalid in ("1", True, -1):
        with pytest.raises(ValueError):
            await account.perform(method, **args, star_count=invalid)
    assert all(c.args[0] == "getBusinessConnection" for c in request.await_args_list)
    request.side_effect = [connection(grant), True, connection(grant, "can_transfer_stars"), True]
    assert await account.perform(method, **args, star_count=0)
    assert await account.perform(method, **args, star_count=1)


async def test_routing_is_fixed(account):
    for cid, owner in [("", 1), ("a", True), ("a", 0)]:
        with pytest.raises(ValueError):
            BusinessAccount(account.client, cid, owner)
    with pytest.raises(CapabilityUnavailable):
        await account.perform("deleteWebhook")
    for extra in ({"business_connection_id": "other"}, {"inline_message_id": "i"}, {"chat_id": -1}):
        with pytest.raises(PermissionDenied):
            await account.perform("editMessageText", **extra)
    account.client._bot.call.assert_not_awaited()


async def test_repost_requires_both_accounts(account):
    method = "repostStory"
    args = {"from_chat_id": 202, "from_story_id": 1, "active_period": 86400}
    request = account.client._bot.call
    source = BusinessAccount(account.client, "def", 202)
    with pytest.raises(PermissionDenied):
        await account.perform(method, **args)
    with pytest.raises(PermissionDenied):
        await account.perform(method, **args, source_account=account)
    request.assert_not_awaited()
    right = "can_manage_stories"
    origin = connection(right, id="def", user={"id": 202})
    request.side_effect = [origin, connection(), origin, connection(right), {"id": 5}]
    with pytest.raises(PermissionDenied):
        await account.perform(method, **args, source_account=source)
    assert await account.perform(method, **args, source_account=source) == {"id": 5}
    request.assert_awaited_with(method, business_connection_id="abc", **args)


async def test_automatic_and_explicit_attachment_names(account):
    request = account.client._bot.call
    request.side_effect = [connection("can_reply"), []]
    upload = Upload(b"photo", "test.jpg")
    media = [{"type": "photo", "media": "attach://upload_0"}, {"type": "photo", "media": upload}]
    await account.perform("sendMediaGroup", chat_id=3, media=media, upload_0=upload)
    sent = request.await_args.kwargs
    assert sent["media"][0] == media[0]
    assert sent["media"][1]["media"] == "attach://upload_0_"
    assert sent["upload_0_"] == sent["upload_0"] == upload
    assert media[1]["media"] is upload
