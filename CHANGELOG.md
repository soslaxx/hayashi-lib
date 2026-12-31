# Changelog

## 0.1.0 · Unreleased

- Added the standalone async Bot API transport, bounded file downloads, multipart uploads and scoped message handlers.
- Added connected-account rights checks, callback handlers and replaceable cursor storage.
- Added `BusinessAccount.perform` with fresh owner and grant checks for messages, profiles, stories, gifts and Stars. Nested uploads use multipart attachments.
- Added optional Telethon integration with local QR login, owner matching and explicit Hybrid permissions.
- Added typed edited-message and deleted-business-message handlers, text/regex/chat/sender/incoming/business filters, `get_me`, `edit_message` and `delete_message`.

Semantic Versioning applies. During 0.x, minor updates may break interfaces. Patch updates preserve documented contracts. No PyPI release has been made.
