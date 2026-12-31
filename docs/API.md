# hayashi_lib · API 0.1

The supported import path is `hayashi_lib`. All networking methods are coroutines or asynchronous iterators. Wrap clients in `async with`, or call `await client.close()` in a finally block.

## Client

`Client(bot_token=None, *, transport=None, storage=None, session=None, grants=(), session_chats=())` accepts a bot token or a custom Transport, an optional verified MTProtoTransport, or a session alone. Passing an existing transport transfers responsibility for closing it to the client. Configure storage on that transport directly.

| Method | Contract |
| --- | --- |
| `run()` | Start a new event loop and sequential dispatch. |
| `await start()` | Dispatch in your existing event loop. On cancellation or errors, close both transports. Handler exceptions propagate. |
| `await close()` | Close transports. This does not revoke a Telegram session. |
| `updates()` | Async iterator of raw update dictionaries. No application-level filtering or deduplication. Use a single consumer. |
| `await dispatch(update)` | Route one trusted update through the registered middleware, filters and handlers. Validate webhooks first. |
| `await call(method, **params)` | Privileged raw Bot API call. Returns the result object. Telegram enforces actual rights. |
| `await get_me()` | Return the bot account through Bot API getMe. |
| `await get_business_connection(connection_id)` | Fetch a fresh BusinessConnection(id, owner_id, is_enabled, rights). The property can_reply reflects the account-level grant. Use require(right, owner_id) to reject disabled or mismatched connections. |
| `await send_message(chat_id, text, **kwargs)` | Bot API sendMessage with optional business_connection_id. Returns a Telegram message dictionary. |
| `await edit_message(chat_id, message_id, text, **kwargs)` | Bot API editMessageText. With business_connection_id it requires can_reply and a positive private chat ID. |
| `await delete_message(chat_id, message_id, **kwargs)` | Delete one Bot API message. With business_connection_id it requires can_delete_all_messages or can_delete_sent_messages; Telegram still verifies authorship. |
| `await send_photo(chat_id, photo, caption="", **kwargs)` | Accept bytes, Upload, a Telegram file ID or a URL. |
| `await send_file(chat_id, file, caption="", **kwargs)` | Send a document. Upload(data, filename) sets an explicit file name. |
| `await download(file_id, max_bytes=20971520)` | Bounded getFile download returning bytes. Both metadata and streamed byte count are checked. |

## BusinessAccount

Create `account = BusinessAccount(client, connection_id, owner_id)` using an independently authenticated owner ID. Each `await account.perform(method, **params)` retrieves the [connection](https://core.telegram.org/bots/api#getbusinessconnection), verifies its ID, enabled state, owner and current [BusinessBotRights](https://core.telegram.org/bots/api#businessbotrights), then returns the raw Bot API result. The call stays on the bot transport. Pass Telegram's exact method name and keyword parameters, omitting `business_connection_id`. Inline message IDs are rejected.

| Method or action | Required grant |
| --- | --- |
| Send or edit messages, send chat actions, stop polls, pin or unpin a message | `can_reply` and a positive private `chat_id`. Requiring the reply grant for pins is a library precaution. Telegram checks chat access and time limits. |
| `readBusinessMessage` | `can_read_messages` and a positive private `chat_id` |
| `deleteBusinessMessages` | `can_delete_all_messages` or `can_delete_sent_messages`. With only the second grant Telegram checks whether this bot sent the messages. |
| `setBusinessAccountName`, `setBusinessAccountUsername`, `setBusinessAccountBio` | `can_edit_name`, `can_edit_username`, `can_edit_bio` respectively |
| `setBusinessAccountProfilePhoto`, `removeBusinessAccountProfilePhoto` | `can_edit_profile_photo` |
| `postStory`, `editStory`, `deleteStory`, `repostStory` | `can_manage_stories`. Reposts require a second authorized `source_account=BusinessAccount(...)` on the same client with this grant and an owner matching `from_chat_id`. |
| `setBusinessAccountGiftSettings` | `can_change_gift_settings` |
| `getBusinessAccountGifts`, `getBusinessAccountStarBalance` | `can_view_gifts_and_stars` |
| `convertGiftToStars`, `deleteBusinessAccountGift` | `can_convert_gifts_to_stars` |
| `transferGift`, `upgradeGift` | `can_transfer_and_upgrade_gifts` plus `can_transfer_stars` for a positive `star_count` |
| `transferBusinessAccountStars` | `can_transfer_stars`. [The destination is the bot's own balance](https://core.telegram.org/bots/api#transferbusinessaccountstars). |

Confirm each change with the owner in your application, including the exact recipient, gift and Star amount for paid actions. Keep the client and connection IDs inside the trusted component. Telegram may reject a request after a successful local check. Do not retry an ambiguous financial operation automatically.

Nested `Upload` objects are replaced by `attach://` references and uploaded as separate multipart fields. Explicit references to named uploads are supported too. Use a fresh JPG for a [static profile photo](https://core.telegram.org/bots/api#inputprofilephotostatic) and a 1080 × 1920 image of at most 10 MB for a [photo story](https://core.telegram.org/bots/api#inputstorycontentphoto).

```python
from hayashi_lib import BusinessAccount, Upload


async def change_photo(account: BusinessAccount, jpeg: bytes) -> None:
    await account.perform(
        "setBusinessAccountProfilePhoto",
        photo={"type": "static", "photo": Upload(jpeg, "profile.jpg")},
    )


async def publish_story(account: BusinessAccount, jpeg: bytes) -> None:
    await account.perform(
        "postStory",
        content={"type": "photo", "photo": "attach://image"},
        image=Upload(jpeg, "story.jpg"),
        active_period=86400,
    )
```

## Events

- `@app.on_message(*predicates)` handles direct Bot API messages and explicitly enabled session messages. `@app.on_business_message(*predicates)` handles new connected-account messages. `@app.on_edited_message(*predicates)` and `@app.on_edited_business_message(*predicates)` handle edited updates; `message.edited` is true for them. Handlers receive `(client, message)`.
- `@app.on_deleted_business_messages()` receives `(client, event)` with `DeletedMessages`: `chat_id`, `message_ids`, `deleted_ids`, `business_connection_id`, `connection` and `raw`. Only enabled private business chats are dispatched; the raw `on_event("deleted_business_messages")` form still receives the original dictionary.
- Filters are synchronous predicates: `filters.command(name, prefixes="/")` matches the entire first token ignoring case (a string is one prefix; pass a tuple for several); `filters.text(fragment, case_sensitive=True)` matches a non-empty substring in text or caption; `filters.regex(pattern, flags=0)` searches text or caption; `filters.chat(*ids)` and `filters.sender(*ids)` match exact integer IDs; `filters.incoming`, `filters.outgoing`, `filters.private` and `filters.business` classify the message. The outgoing filter requires account identity and excludes forwarded and bot-generated messages. Filters do not check your application's allowlist.
- `@app.on_callback_query()` receives `(client, query)`. Check `query.sender_id`, validate `query.data` and call `await query.answer(text="", show_alert=False)`. Original fields are in `query.raw`.
- `@app.on_event(name)` receives the raw inner dictionary after message checks and middleware. Examples include business_connection, edited_business_message, deleted_business_messages and inline_query.
- `@app.middleware` takes `(client, event, call_next)`. The event is a Message, CallbackQuery, DeletedMessages or dictionary. Return immediately to stop dispatch, or await call_next() once. Registered typed handlers execute before raw handlers in registration order. Handlers with multiple filters require all filters to pass.

See [buttons.py](../examples/buttons.py) for middleware and callbacks, [ping.py](../examples/ping.py) for both message types, and [offline.py](../examples/offline.py) for local dispatch.

## Message

Fields include `id`, `chat_id`, `sender_id`, `text`, `raw_text`, `args`, `out`, `is_private`, `connection`, `business_connection_id`, `via_session` and the original `raw` dictionary. The text can come from a caption. The context is bound to the message. Do not mutate the underlying payload.

| Awaitable | Effect |
| --- | --- |
| `answer(text)`, `respond(text)`, `reply(text)` | Send through the original transport. Reply includes the original message ID. Bot API methods accept additional formatting arguments. Session text is plain. |
| `edit(text)` | Edit via Bot API with account and time checks. Rejected edits are reported. |
| `delete()` | Use deleteBusinessMessages or deleteMessage according to context. |
| `mark_read()` | Read a business message when granted can_read_messages. |
| `get_reply_message()` | Embedded same-chat reply or None. No implicit history query. |
| `download_media(max_bytes=20971520)` | Download a supported attachment via Bot API. |
| `reply_photo(photo, caption="")`, `reply_video(video, caption="")`, `reply_voice(voice, caption="")`, `reply_video_note(video_note)`, `reply_dice(emoji="🎲")` | Send a Bot API media reply in the same conversation, retaining its business connection. |

## Session and Hybrid

Use `MTProtoTransport(api_id, api_hash, session=None)` only inside a trusted host. To authorize locally call `await session.login_qr(owner_id, show_qr, password)` on a fresh instance. The asynchronous show_qr(url) callback displays a QR code locally and returns promptly. The asynchronous password() callback reads two-factor input only when Telegram asks for it. Never send either through a bot. A timeout ends this attempt. Create a fresh instance to retry. The returned string is a bearer secret. Store only an encrypted copy.

For restoration pass the decrypted value in the constructor, then call `await session.connect(owner_id)`. It returns the verified account ID. New logins with a different account trigger a revocation attempt. On failure check Telegram's active devices. `await session.close()` disconnects without revocation. `await session.logout()` requests revocation and closes locally, raising on failed confirmation.

| High-level method | Explicit grant | Chat scope |
| --- | --- | --- |
| `await client.create_channel(title, about="")` | create_channel | Account-wide |
| `await client.history(chat_id, limit=20)` | history | session_chats, 1–100 messages |
| `await client.send_as_user(chat_id, text, reply_to=None)` | send_message | session_chats |
| `client.updates()` session input | updates | session_chats |

Inspect `client.capabilities` for can_create_channel, can_read_history, can_send_as_user and can_receive_outgoing. Passing a session alone grants no operations. For Hybrid mode pass both a bot token and a verified session. Grant only the requested operations and chat IDs. The first matching outgoing event wins in `dispatch`. There is no automatic switch from a rejected Business request to MTProto.

The underlying trusted adapter exposes `create_channel(title, about="", megagroup=False)`, `history(chat_id, limit=20)`, `send_message(chat_id, text, reply_to=None)`, `owner_id` and `updates()` directly. Direct adapter calls bypass Client's grants. The session iterator yields outgoing messages with transport set to mtproto and a message dictionary containing message_id, text, date, chat and from. Session edits, deletes, rich media and inline forms are unavailable in this version. Some numeric peer IDs require Telegram entity data from a previous interaction in the current session.

## Extension points and failures

`BotAPITransport(bot_token, storage=None, requests_per_second=25, max_wait=30, poll_timeout=30, allowed_updates=())` uses keyword-only options. Transport implementations supply async call, download, close and an updates async iterator. For non-default Bot API events configure allowed_updates explicitly. Each Storage supplies async get(key) returning an integer or None and async set(key, value). Cursor key offset is per bot. MemoryStorage is ephemeral. Cursor advancement happens only as iteration continues. An interrupted handler may be retried after restart. Persist your own idempotency keys for side effects.

All Telegram-facing library exceptions derive from HayashiError. TelegramError exposes method and code. RetryAfter exposes seconds. TransportError means delivery status may be unknown. CapabilityUnavailable includes SessionRequired, PermissionDenied, ConnectionInvalid, MessageEditUnavailable and FileTooLarge. Inspect the error type before retrying. Avoid retrying non-idempotent writes after ambiguous network failures.
