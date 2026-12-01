import argparse
import base64
import configparser
import dataclasses
import hashlib
import html.parser
import http.client
import json
import os
import pathlib
import re
import select
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class ListenerError(Exception):
    pass


class _Retry(Exception):
    def __init__(self, retry_after=0):
        self.retry_after = retry_after


class _Expired(Exception):
    pass


class _Unauthorized(Exception):
    pass


@dataclasses.dataclass(frozen=True, repr=False)
class _Profile:
    site: str
    email: str
    key: str
    cert_bundle: str | None

    @classmethod
    def load(cls, path):
        config = configparser.ConfigParser(interpolation=None)
        try:
            with path.open(encoding="utf-8") as source:
                config.read_file(source)
            fields = config["api"]
            site = fields["site"].removesuffix("/")
            if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?", site):
                raise ValueError
            origin = urllib.parse.urlsplit(site)
            host = origin.hostname
            label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
            if not host or len(host) > 253 or not all(re.fullmatch(label, part) for part in host.split(".")):
                raise ValueError
            if origin.port == 0 or not fields["email"] or not fields["key"]:
                raise ValueError
            return cls(site, fields["email"], fields["key"], fields.get("cert_bundle"))
        except FileNotFoundError:
            raise
        except (configparser.Error, KeyError, ValueError, OSError):
            raise ListenerError("Check the private Zulip profile and its HTTPS site.") from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Zulip:
    def __init__(self, profile):
        self.profile = profile
        token = f"{profile.email}:{profile.key}".encode()
        self.authorization = "Basic " + base64.b64encode(token).decode("ascii")
        try:
            context = ssl.create_default_context(cafile=profile.cert_bundle)
        except (ValueError, OSError):
            raise ListenerError("Check the Zulip certificate bundle.") from None
        self.opener = urllib.request.build_opener(
            _NoRedirect(), urllib.request.HTTPSHandler(context=context)
        )

    def request(self, method, endpoint, **params):
        form = urllib.parse.urlencode({
            key: value if isinstance(value, str) else json.dumps(value)
            for key, value in params.items()
        })
        url = f"{self.profile.site}/api/v1/{endpoint}"
        body = None
        if method == "GET":
            if form:
                url += "?" + form
        else:
            body = form.encode("ascii")
        request = urllib.request.Request(
            url, data=body, method=method,
            headers={"Authorization": self.authorization, "User-Agent": "zulip-mention-listener/0.1"},
        )
        try:
            with self.opener.open(request, timeout=90) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            with exc:
                if exc.code == 401:
                    raise _Unauthorized from None
                if exc.code == 429 or (exc.code == 400 and endpoint == "events"):
                    try:
                        error = json.load(exc)
                    except (OSError, http.client.HTTPException):
                        raise _Retry from None
                    except ValueError:
                        error = None
                    if exc.code == 429:
                        after = error.get("retry-after") if isinstance(error, dict) else None
                        if type(after) in (int, float) and 0 < after <= threading.TIMEOUT_MAX:
                            raise _Retry(after) from None
                        raise _Retry from None
                    if isinstance(error, dict) and error.get("code") == "BAD_EVENT_QUEUE_ID":
                        raise _Expired from None
                if exc.code == 408 or 500 <= exc.code < 600:
                    raise _Retry from None
                raise ListenerError(f"Zulip rejected {endpoint} (HTTP {exc.code}).") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ssl.SSLCertVerificationError):
                raise ListenerError("Zulip TLS certificate verification failed.") from None
            raise _Retry from None
        except (OSError, http.client.HTTPException):
            raise _Retry from None
        except ValueError:
            raise ListenerError("Zulip returned invalid JSON.") from None
        if not isinstance(result, dict) or result.get("result") != "success":
            raise ListenerError("Zulip returned an unsuccessful response.")
        return result


class _Mention(html.parser.HTMLParser):
    def __init__(self, user_id):
        super().__init__()
        self.user_id = str(user_id)
        self.excluded_depth = 0
        self.found = False

    def handle_starttag(self, tag, attrs):
        if tag in ("blockquote", "code", "pre"):
            self.excluded_depth += 1
        if self.excluded_depth or tag != "span":
            return
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if ("user-mention" in classes and "silent" not in classes
                and attrs.get("data-user-id") == self.user_id):
            self.found = True

    def handle_endtag(self, tag):
        if tag in ("blockquote", "code", "pre") and self.excluded_depth:
            self.excluded_depth -= 1


def _number(value, minimum):
    if type(value) is not int or value < minimum:
        raise ListenerError("Zulip returned an invalid numeric ID.")
    return value


def _notice(event, user_id, site):
    if event["type"] != "message":
        return None
    if not isinstance(event["flags"], list):
        raise ListenerError("Zulip returned invalid message flags.")
    if "mentioned" not in event["flags"]:
        return None
    message = event["message"]
    if message["content_type"] != "text/html":
        raise ListenerError("Zulip returned an unrendered message.")
    parser = _Mention(user_id)
    parser.feed(message["content"])
    parser.close()
    if parser.found:
        message_id = _number(message["id"], 1)
        return f"Zulip mention: {site}/#narrow/id/{message_id}"
    return None


def _listen(path, emit, sleep=time.sleep, connect=_Zulip):
    profile = _Profile.load(path)
    api = connect(profile)
    user_id = None
    queue = None
    cursor = -1
    verify_user = True
    gap_reported = False
    delay = 1
    while True:
        try:
            if verify_user:
                account = api.request("GET", "users/me")
                if account["is_bot"] is not True:
                    raise ListenerError("Select the session bot's Zulip profile.")
                actual = _number(account["user_id"], 1)
                if user_id is not None and user_id != actual:
                    raise ListenerError("The refreshed Zulip profile belongs to another user.")
                user_id = actual
                verify_user = False
            if queue is None:
                registration = api.request("POST", "register", event_types=["message"],
                                           fetch_event_types=[], apply_markdown=True,
                                           narrow=[["is", "mentioned"]])
                queue = registration["queue_id"]
                if not isinstance(queue, str) or not queue:
                    raise ListenerError("Zulip returned an invalid event queue.")
                cursor = _number(registration["last_event_id"], -1)
                print("Listening for Zulip mentions.", file=sys.stderr, flush=True)
            result = api.request("GET", "events", queue_id=queue, last_event_id=cursor)
            if not isinstance(result["events"], list):
                raise ListenerError("Zulip returned an invalid event list.")
            for event in result["events"]:
                event_id = _number(event["id"], 0)
                if event_id <= cursor:
                    continue
                notice = _notice(event, user_id, profile.site)
                if notice is not None:
                    emit(notice)
                cursor = event_id
            delay = 1
            gap_reported = False
        except _Expired:
            if gap_reported:
                sleep(delay)
                delay = min(delay * 2, 30)
            else:
                emit("Zulip mention listener lost its event queue. Check Zulip for missed mentions.")
                gap_reported = True
            queue = None
        except _Retry as exc:
            if delay == 1:
                print("Zulip connection interrupted. Retrying.", file=sys.stderr, flush=True)
            sleep(max(delay, exc.retry_after))
            delay = min(delay * 2, 30)
        except _Unauthorized:
            refreshed = _Profile.load(path)
            if refreshed.site != profile.site or refreshed.email != profile.email:
                raise ListenerError("The refreshed Zulip profile has a different identity.") from None
            if refreshed.key == profile.key:
                raise ListenerError("Zulip refused authentication. Refresh enrollment and restart the listener.") from None
            profile = refreshed
            api = connect(profile)
            verify_user = True
        except (KeyError, TypeError, AttributeError):
            raise ListenerError("Zulip returned an incomplete event or response.") from None


def _session_profile(harness, session_id):
    if not session_id:
        raise ListenerError("The harness did not provide a session ID.")
    name = hashlib.sha256(f"{harness}:{session_id}".encode()).hexdigest()
    return pathlib.Path.home() / ".config" / "pony-zulip" / "sessions" / name / "zuliprc"


def _exit_on_disconnect():
    watcher = select.poll()
    watcher.register(sys.stdout.fileno(), 0)
    watcher.poll()
    os._exit(0)


def main():
    parser = argparse.ArgumentParser(prog="zulip-mention-listener",
                                     description="Listen for this session bot's direct Zulip mentions.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--profile", type=pathlib.Path, help="private zuliprc path printed by enrollment")
    source.add_argument("--claude", action="store_true", help="run as a Claude Code plugin monitor")
    source.add_argument("--codex", metavar="THREAD_ID", help="print notices for a Codex session bot to stdout (diagnostic only)")
    args = parser.parse_args()

    def emit(line):
        print(line, flush=True)

    try:
        if args.claude or args.codex is not None:
            threading.Thread(target=_exit_on_disconnect, daemon=True).start()
            if args.claude:
                if os.environ.get("CODEX_THREAD_ID"):
                    raise ListenerError("Start Claude with CODEX_THREAD_ID unset before enrolling.")
                path = _session_profile("claude", os.environ.get("CLAUDE_CODE_SESSION_ID"))
            else:
                path = _session_profile("codex", args.codex)
            while not path.is_file():
                time.sleep(0.25)
        else:
            path = args.profile
        _listen(path, emit)
    except (FileNotFoundError, PermissionError):
        error = "Cannot open the session's private Zulip profile."
    except ListenerError as exc:
        error = str(exc)
    except (BrokenPipeError, KeyboardInterrupt):
        return 0
    else:
        return 0
    print(f"Zulip mention listener stopped. {error}", file=sys.stderr, flush=True)
    if args.claude or args.codex is not None:
        emit(f"Zulip mention listener stopped. {error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
