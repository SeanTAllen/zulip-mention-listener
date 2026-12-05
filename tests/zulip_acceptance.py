import argparse
import contextlib
import os
from pathlib import Path
import queue
import subprocess
import threading
import uuid

from realm.fixture import CHANNEL, GROUP, Realm


def _collect(stream, lines):
    for line in stream:
        lines.put(line.rstrip())
    lines.put(None)


def run(directory):
    realm = Realm(directory)
    topic = "filter-" + uuid.uuid4().hex
    names = ("alpha", "bravo")
    users = {name: realm.request("users/me", profile=name) for name in names}
    realm.request(f"bots/{users['alpha']['user_id']}", {"default_events_register_stream": CHANNEL},
                  method="PATCH")
    mentions = {name: f"@**{user['full_name']}|{user['user_id']}**" for name, user in users.items()}

    def send(content):
        return realm.request("messages", {"type": "channel", "to": CHANNEL,
                                          "topic": topic, "content": content})["id"]

    replies = topic + "-replies"
    def post(profile, content):
        return realm.request("messages", {"type": "channel", "to": CHANNEL,
                                          "topic": replies, "content": content}, profile=profile)["id"]

    post("alpha", "I started this topic before the listener registered.")
    outputs = {}
    expected = {name: [] for name in names}
    script = Path(__file__).resolve().parents[1] / "bin" / "zulip-mention-listener"
    with contextlib.ExitStack() as cleanup:
        for name in names:
            proc = cleanup.enter_context(subprocess.Popen(
                [script, "--profile", directory / f"{name}.zuliprc"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ))
            cleanup.callback(proc.kill)
            outputs[name] = queue.Queue()
            ready = queue.Queue()
            for stream, target in ((proc.stdout, outputs[name]), (proc.stderr, ready)):
                threading.Thread(target=_collect, args=(stream, target), daemon=True).start()
            if ready.get(timeout=15) != "Listening for Zulip mentions.":
                raise RuntimeError(f"{name} did not register an event queue")
        for name in names:
            expected[name].append(send(mentions[name]))
        recipient = [users["alpha"]["user_id"]]
        realm.request("messages", {"type": "direct", "to": recipient, "content": "plain direct message"})
        dm = realm.request("messages", {"type": "direct", "to": recipient, "content": mentions["alpha"]})
        expected["alpha"].append(dm["id"])
        a = mentions["alpha"]
        group = f"@*{GROUP}*"
        for alias in ("all", "channel", "everyone"):
            mid = send(f"@**{alias}**")
            for name in names:
                expected[name].append(mid)
        owner_only = topic + "-channel"
        realm.request("users/me/subscriptions", {"subscriptions": [{"name": owner_only}]})
        realm.request("messages", {"type": "channel", "to": owner_only, "topic": topic, "content": "@**all**"})
        for content in (group, "@**topic**", "@_**all**", "> @**channel**", "`@**everyone**`", a.replace("@**", "@_**"), f"> {users['alpha']['full_name']}",
                        f"`{a}`", f"> {a}\n\n{group}", a.replace("@**", "@_**") + " " + group):
            send(content)
        edited = send("message before edit")
        realm.request(f"messages/{edited}", {"content": a}, method="PATCH")
        expected["alpha"].append(send(f"{a} {group} {a}"))
        barrier = send(" ".join(mentions.values()))
        for name in names:
            expected[name].append(barrier)
            for message_id in expected[name]:
                notice = outputs[name].get(timeout=15)
                link = f"https://{realm.host}/#narrow/id/{message_id}"
                if notice != f"Zulip mention: {link}":
                    raise AssertionError(f"{name} expected message {message_id}, received {notice!r}")
                message = realm.request(f"messages/{message_id}", profile=name)["message"]
                if message["id"] != message_id:
                    raise AssertionError(f"Message {message_id} did not resolve for {name}")
        first_reply = post("owner", "Reply to the post from before registration")
        post("alpha", mentions["alpha"])
        reply = post("bravo", "Reply from another bot")
        mention = post("owner", mentions["alpha"])
        wildcard = post("owner", "@**channel** " + mentions["alpha"])
        barrier = send(" ".join(mentions.values()))
        def check(name, notices):
            for kind, mid in notices:
                line = outputs[name].get(timeout=15)
                expected_line = f"Zulip {kind}: https://{realm.host}/#narrow/id/{mid}"
                if line != expected_line:
                    raise AssertionError(f"{name} expected {expected_line!r}, received {line!r}")

        for name, notices in (
            ("alpha", [("topic reply", first_reply), ("topic reply", reply), ("mention", mention), ("mention", wildcard), ("mention", barrier)]),
            ("bravo", [("topic reply", mention), ("mention", wildcard), ("mention", barrier)]),
        ):
            check(name, notices)

        subscriptions = realm.request("users/me/subscriptions", profile="bravo")["subscriptions"]
        channel_id = next(item["stream_id"] for item in subscriptions if item["name"] == CHANNEL)

        def follow(name, policy):
            realm.request("user_topics", {"stream_id": channel_id, "topic": topic,
                                          "visibility_policy": policy}, profile=name)

        follow("bravo", 3)
        ordinary = send("Followed before posting")
        overlap = send(mentions["bravo"])
        check("bravo", [("topic reply", ordinary), ("mention", overlap)])
        follow("bravo", 0)
        send("Unfollowed before posting")
        barrier = send(" ".join(mentions.values()))
        for name in names:
            check(name, [("mention", barrier)])

        follow("alpha", 3)
        realm.request("messages", {"type": "channel", "to": CHANNEL, "topic": topic,
                                   "content": "Participating while following"}, profile="alpha")
        both = send("Followed and participated")
        check("alpha", [("topic reply", both)])
        follow("alpha", 0)
        still_participating = send("Unfollowed after posting")
        barrier = send(" ".join(mentions.values()))
        check("alpha", [("topic reply", still_participating), ("mention", barrier)])
        check("bravo", [("mention", barrier)])
    print("Passed real Zulip topic replies, mention filtering and message link checks for both bots.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("realm_directory", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    run(args.realm_directory.resolve())
