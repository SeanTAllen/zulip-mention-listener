#!/usr/bin/env bash
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "$0")" && pwd)

if docker compose version >/dev/null 2>&1; then
  compose=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  compose=(docker-compose)
else
  echo "Docker Compose v2.24.4 or later is required." >&2
  exit 1
fi

endpoint=$(docker context inspect --format '{{(index .Endpoints "docker").Host}}')
case "$endpoint" in
  unix://*|npipe://*) ;;
  *) echo "The realm fixture requires a local Docker engine." >&2; exit 1 ;;
esac

stack() {
  "${compose[@]}" --project-directory "$fixture" -p "$project" \
    --env-file "$fixture/.env" -f "$fixture/compose.yaml" -f "$fixture/compose.override.yaml" "$@"
}

cleanup() {
  stack down --volumes && rm -rf -- "$fixture"
}

case "${1:-}" in
  up)
    fixture=$(mktemp -d "${TMPDIR:-/tmp}/zulip-mention-realm.XXXXXXXX")
    project=zml-$(openssl rand -hex 8)
    printf '%s\n' "$project" > "$fixture/project"
    echo "Starting Zulip in $fixture" >&2
    trap 'rm -rf -- "$fixture"' EXIT
    cd "$fixture"
    curl --fail --silent --show-error --location --max-time 60 \
      https://raw.githubusercontent.com/zulip/docker-zulip/13.3-0/compose.yaml -o compose.yaml
    python3 - <<'PY'
from hashlib import sha256
from pathlib import Path

digest = sha256(Path("compose.yaml").read_bytes()).hexdigest()
if digest != "b427dab1592410397d7a7ee0c71cca8a2c683d441c779a6ddf64edb098acaac9":
    raise SystemExit("Unexpected Zulip 13.3 Compose template digest")
PY
    cp "$here/compose.override.yaml" .
    mkdir -m 755 certs
    openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj /CN=localhost.localdomain \
      -addext 'subjectAltName=DNS:localhost.localdomain,IP:127.0.0.1' \
      -keyout certs/zulip.key -out certs/zulip.combined-chain.crt >/dev/null 2>&1
    chmod 644 certs/zulip.combined-chain.crt
    python3 - <<'PY'
import ipaddress
import socket
from pathlib import Path

addresses = socket.getaddrinfo("localhost.localdomain", 443, type=socket.SOCK_STREAM)
if not all(ipaddress.ip_address(addr[4][0]).is_loopback for addr in addresses):
    raise SystemExit("localhost.localdomain must resolve to loopback")
with socket.socket() as server:
    server.bind(("127.0.0.1", 0))
    Path("port").write_text(str(server.getsockname()[1]))
PY
    {
      printf 'FIXTURE_PORT=%s\n' "$(<port)"
      for key in POSTGRES_PASSWORD MEMCACHED_PASSWORD RABBITMQ_PASSWORD REDIS_PASSWORD SECRET_KEY EMAIL_PASSWORD; do
        printf 'ZULIP__%s=%s\n' "$key" "$(openssl rand -hex 32)"
      done
    } > .env
    unset FIXTURE_PORT ZULIP__POSTGRES_PASSWORD ZULIP__MEMCACHED_PASSWORD ZULIP__RABBITMQ_PASSWORD \
      ZULIP__REDIS_PASSWORD ZULIP__SECRET_KEY ZULIP__EMAIL_PASSWORD
    stack config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
ports = [(name, p.get("host_ip"), p["target"], str(p["published"]))
         for name, service in services.items() for p in service.get("ports", [])]
if ports != [("database", "127.0.0.1", 443, sys.argv[1])]:
    raise SystemExit("Compose must publish only the fixture HTTPS port on IPv4 loopback")
' "$(<port)"
    trap 'cleanup >&2' EXIT
    stack up --no-build --pull missing -d --wait --wait-timeout 360 >&2
    stack ps -q zulip > container
    python3 "$here/fixture.py" "$fixture" init >&2
    trap - EXIT
    printf '%s\n' "$fixture"
    ;;
  down)
    fixture=$(cd -- "${2:?expected a fixture directory}" && pwd -P)
    project=$(<"$fixture/project")
    [[ ${fixture##*/} == zulip-mention-realm.* && $project =~ ^zml-[0-9a-f]{16}$ ]]
    cleanup
    ;;
  *)
    echo "Usage: $0 up | down FIXTURE_DIRECTORY" >&2
    exit 2
    ;;
esac
