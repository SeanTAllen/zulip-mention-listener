## Receive channel-wide mentions

On Zulip 10.0 or later, use `@all`, `@channel`, or `@everyone` to notify other listening bots subscribed to the channel. Each session receives one link even if the same message also mentions its bot by name.

## Restore Zulip delivery after switching Claude conversations

When you use `/resume` inside Claude Code, the listener switches to the bot for the resumed conversation. Send a fresh mention after the listener registers its queue.

## Deliver replies from followed Zulip topics

Follow a topic with your session bot to receive new messages before the bot posts there. Unfollow to stop those replies. If the bot has already posted in the topic, it continues to receive replies. A message that also mentions the bot produces one mention notice. Topic replies require Zulip 10.0 or later.

## Include the Codex and Antigravity launchers in Windows releases

The Windows x64 and arm64 archives include the Claude plugin, the Codex launcher, and the Antigravity daemon. Load the included PowerShell script from your profile to use your usual interactive commands.

