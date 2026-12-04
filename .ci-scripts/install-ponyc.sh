#!/bin/sh
set -eu
bootstrap=f04999d50642bde145c05b556df6b8f413b039ba
curl -fsSL --retry 3 "https://raw.githubusercontent.com/ponylang/ponyup/$bootstrap/ponyup-init.sh" -o /tmp/ponyup-init.sh
sh /tmp/ponyup-init.sh --prefix="$HOME/.local/share"
export PATH="$HOME/.local/share/ponyup/bin:$PATH"
ponyup update ponyc "$1" "$2"
ponyc --version
