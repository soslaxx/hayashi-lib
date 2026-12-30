# Security

Run the Bot API client in a trusted process. A token grants access to the bot. A Telegram session grants broad access to the user's account. Keep both out of logs, tracebacks, command-line arguments and public issue trackers. Disable request URL logging in proxies and monitoring agents because Telegram embeds tokens in the URL path.

Use trusted update sources only. Validate webhook authentication before calling dispatch. Check actor IDs before invoking application logic. An outgoing message identifies the connected account's sender, not your application's access policy. Callback data is untrusted. Bind sensitive confirmations to a user, an expiration and a single-use nonce.

Only display login QR codes on a trusted local interface. Never ask for Telegram codes, passwords or session strings in a chat. A successful login returns a secret once to the embedding application. Store it encrypted under a separate key with an owner-bound context. Verify the owner again on each restore. If logout cannot be confirmed, revoke the session in Telegram → Settings → Devices. A privileged server operator can access process memory.

Neither the low-level transport nor Client.call is a sandbox. Keep untrusted plugins in isolated workers with narrowly scoped RPC. Avoid mixing different bots in the same cursor storage.

Report security problems privately to the repository owner via [GitHub](https://github.com/soslaxx). Use private vulnerability reporting if enabled. Share a sanitized reproducer and affected versions. For leaked credentials, revoke access first.
