import argparse
import base64
import configparser
import http.client
import json
import os
import re
import ssl
import subprocess
from pathlib import Path
from urllib.parse import urlencode


CHANNEL = "listen-test"
GROUP = "fixture-members"
OWNER = "owner@example.com"


class Realm:
    def __init__(self, directory):
        self.directory = directory.resolve()
        self.port = int((self.directory / "port").read_text())
        self.host = f"localhost.localdomain:{self.port}"
        self.ca = self.directory / "certs/zulip.combined-chain.crt"
        self.tls = ssl.create_default_context(cafile=self.ca)

    def request(self, endpoint, data=None, *, profile="owner", method=None):
        headers = {"Host": self.host}
        if profile:
            config = configparser.ConfigParser(interpolation=None)
            with (self.directory / f"{profile}.zuliprc").open() as source:
                config.read_file(source)
            api = config["api"]
            credentials = f"{api['email']}:{api['key']}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(credentials).decode()
        if data is None:
            body = None
        else:
            fields = {key: value if isinstance(value, str) else json.dumps(value)
                      for key, value in data.items()}
            body = urlencode(fields)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        connection = http.client.HTTPSConnection("127.0.0.1", self.port, context=self.tls, timeout=30)
        try:
            method = method or ("GET" if data is None else "POST")
            connection.request(method, f"/api/v1/{endpoint}", body, headers)
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Zulip {method} {endpoint} returned HTTP {response.status}")
            return json.load(response)
        finally:
            connection.close()

    def save_profile(self, name, email, key):
        config = configparser.ConfigParser(interpolation=None)
        config["api"] = {"email": email, "key": key, "site": f"https://{self.host}",
                         "cert_bundle": str(self.ca)}
        with (self.directory / f"{name}.zuliprc").open("w") as output:
            config.write(output)

    def create_bot(self, name):
        display_name = f"Fixture {name.title()}"
        self.request("bots", {"short_name": name, "full_name": display_name})
        bots = self.request("bots")["bots"]
        bot = next(bot for bot in bots if bot["full_name"] == display_name)
        self.save_profile(name, bot["username"], bot["api_key"])
        self.request("users/me/subscriptions", {"subscriptions": [{"name": CHANNEL}]}, profile=name)
        return self.request("users/me", profile=name)["user_id"]

    def initialize(self):
        version = self.request("server_settings", profile=None)["zulip_version"]
        if version != "13.3":
            raise RuntimeError(f"Expected Zulip 13.3, received {version}")
        container = (self.directory / "container").read_text().strip()
        manage = ["docker", "exec", "-u", "zulip", container,
                  "/home/zulip/deployments/current/manage.py"]
        subprocess.run([*manage, "create_realm", "Listener fixture", OWNER, "Fixture Owner"], check=True)
        code = ("from zerver.models import UserProfile; "
                f"print(UserProfile.objects.get(delivery_email={OWNER!r}).api_key)")
        result = subprocess.run([*manage, "shell", "-c", code], capture_output=True, check=True, text=True)
        self.save_profile("owner", OWNER, result.stdout.splitlines()[-1])
        self.request("users/me/subscriptions", {"subscriptions": [{"name": CHANNEL}]})
        members = [self.create_bot(name) for name in ("alpha", "bravo")]
        self.request("user_groups/create", {"name": GROUP, "description": "Listener test", "members": members})

    def send(self, content):
        result = self.request("messages", {"type": "channel", "to": CHANNEL,
                                         "topic": "acceptance", "content": content})
        print(result["id"])


def bot_name(value):
    if value == "owner" or not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", value):
        raise argparse.ArgumentTypeError("expected a lowercase bot name")
    return value


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("bot").add_argument("name", type=bot_name)
    mention = commands.add_parser("mention")
    mention.add_argument("name", type=bot_name)
    mention.add_argument("text")
    commands.add_parser("group").add_argument("text")
    commands.add_parser("send").add_argument("content")
    args = parser.parse_args()
    realm = Realm(args.directory)
    if args.command == "init":
        realm.initialize()
    elif args.command == "bot":
        print(realm.create_bot(args.name))
    elif args.command == "mention":
        user = realm.request("users/me", profile=args.name)
        realm.send(f"@**{user['full_name']}|{user['user_id']}** {args.text}")
    elif args.command == "group":
        realm.send(f"@*{GROUP}* {args.text}")
    else:
        realm.send(args.content)


if __name__ == "__main__":
    main()
