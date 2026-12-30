# Transport design and verification

## Sources and decisions

The official [Bot API](https://core.telegram.org/bots/api), [bot features](https://core.telegram.org/bots/features), [Telegram APIs](https://core.telegram.org/api), [Business overview](https://core.telegram.org/api/business), [connected bot protocol](https://core.telegram.org/api/bots/connected-business-bots), [QR login](https://core.telegram.org/api/qr-login) and [MTProto method directory](https://core.telegram.org/methods) describe different authorization contexts. The Bot API reference reviewed lists version 10.5. The library uses the HTTP API through aiohttp. The optional [Telethon 1.x](https://docs.telethon.dev/en/stable/) dependency owns the MTProto protocol, authorization, reconnection and cryptography. Telethon and aiohttp are independently maintained projects. They are installed as dependencies.

[Heroku at 56a4045](https://github.com/Heroku-userbot/Heroku/tree/56a404508d0f92f34aa72ce68af9897a905ad3f1/heroku) installs handlers on a per-user herokutl client, uses QR sign-in in main.py, and extends send methods in tl_cache.py. The earlier server-mode implementation mapped messages to respond, reply, edit and media methods. Its nested server-mode variant introduced connection-to-owner lookup and a context variable. These are useful source-level conventions. Hayashi binds the connection directly to each Message and rechecks ownership before sending. Errors never default to a server administrator. Missing entity data never yields a synthetic owner. This is an independent implementation. Module loading, sandboxing and Heroku imports belong to [Core](https://github.com/soslaxx/hayashi).

The Python package index already has an unrelated [hayashi](https://pypi.org/project/hayashi/) project. The hayashi-lib JSON endpoint returned 404 during development. That does not reserve a project name. Recheck availability before any future publication.

## Event flow

```mermaid
flowchart TD
    Poll[Bot API long poll] --> Raw[Raw updates]
    User[Verified MTProto session] --> Scope{Explicit updates grant and chat?}
    Scope -->|yes| Raw
    Raw --> Dispatch[dispatch]
    Dispatch --> Account[Resolve connected owner and skip bot echoes]
    Account --> Once[Bounded per-account deduplication]
    Once --> Middleware[Application access middleware]
    Middleware --> Handler[Filters and handlers]
    Handler --> Check{Original transport and current grants}
    Check --> Bot[Bot API request]
    Check --> Session[Authorized session request]
    Check --> Error[Typed rejection]
```

Per-client deduplication keeps 4,096 outgoing account/chat/message keys in memory. It depends on matching IDs across both transports. Session echo suppression retains 1,024 sent IDs and excludes messages with via_business_bot_id. A restart resets these in-memory windows. Custom polling consumers must implement their own policy. Use durable idempotency constraints in multi-process applications.

## Business constraints

The [Update](https://core.telegram.org/bots/api#update) contract lists business_connection, business_message, edited_business_message and deleted_business_messages separately. No guarantee covers every manually typed command across every chat. Restrict command routing to verified outbound events. Handle connection state and delete/edit events separately. Telegram can change access before a request completes.

[BusinessBotRights](https://core.telegram.org/bots/api#businessbotrights) defines can_reply for private chats with incoming activity in the preceding 24 hours. Telegram checks actual chat eligibility and timing. A connected account's outgoing command alone does not open the window. [Editing](https://core.telegram.org/bots/api#editmessagetext) has a separate 48-hour limit for business messages sent outside the bot without an inline keyboard. [Deletion](https://core.telegram.org/bots/api#deletebusinessmessages) has distinct rights for a bot's own messages and other messages. No local policy overrides a Telegram rejection.

## Verification

The offline suite uses an HTTP loopback server and real multipart encoding, custom transports, locally constructed events and simulated MTProto network calls. It checks QR waiter ordering, 2FA callbacks, account mismatch, failed revocation, altered permissions, callback routing, bounded downloads, cancellation and cross-source duplicates.

Live Telegram verification remains pending. With an isolated test account and a second consenting participant, complete these steps without logging message bodies or credentials.

1. Run examples/ping.py with the test bot. Check .ping privately and verify that an unrelated account gets no answer.
2. Connect one private test chat and allow replies. Receive an incoming message. Type .ping as the account and record only the kind of update, sender match and presence of sender_business_bot. Confirm exactly one answer if delivered. Repeat as the peer and expect no answer.
3. Disable replies, reconnect, then disconnect. Confirm that writes are rejected for revoked accounts. Repeat after the 24-hour window closes. Receipt of an update and permission to respond are independent results.
4. Send an edited message and delete it. Confirm the respective update kinds using a trusted raw consumer. Do not run that consumer alongside another poller.
5. On a trusted terminal authorize a new test session using QR and 2FA. Try a mismatched account, verify rejection, then repeat with the correct account. Revoke in Telegram and confirm that reconnect fails.
6. In Hybrid mode explicitly grant one chat and the updates and send_message operations. Log only equality of message IDs between transports. Confirm one command execution and no action in another chat. Revoke the session and verify ordinary Bot API delivery continues.
