## Keep a session’s Zulip bot when moving to another machine

After restoring a conversation on a new machine, use `zulip-enroll --import-profile USER_ID < private-zuliprc` to keep its bot and subscriptions. The command verifies the bot with Zulip. The launcher reuses the saved profile when you restart the session.
