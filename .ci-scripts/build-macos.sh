#!/bin/bash
set -euo pipefail
sh .ci-scripts/install-ponyc.sh "$1" "$2"
export PATH="$HOME/.local/share/ponyup/bin:$PATH"
openssl=$(brew --prefix openssl@3)
sdk=$(xcrun --show-sdk-path)
mkdir -p build/openssl dist
cp "$openssl/lib/libcrypto.a" "$openssl/lib/libssl.a" build/openssl/
export MACOSX_DEPLOYMENT_TARGET=15.0
make build build/listener-tests OPENSSL_MAJOR=3 \
  NATIVE_CFLAGS="-I$openssl/include -I$sdk/usr/include/libxml2" \
  PONYCFLAGS="--cpu=$3 --triple=$(uname -m)-apple-macosx15.0.0 -L $PWD/build/openssl"
build/listener-tests
exe=bin/zulip-mention-listener
case "$4" in
  x64) arch=x86_64 ;;
  arm64) arch=arm64 ;;
esac
lipo "$exe" -verify_arch "$arch"
otool -L "$exe" | tee build/install-names
awk 'NR > 1 && $1 !~ /^\/(usr\/lib|System\/Library)\// { exit 1 }' build/install-names
tar -czf "dist/zulip-mention-listener-macos-$4-ponyc-$2.tar.gz" -C bin zulip-mention-listener -C "$PWD" LICENSE
