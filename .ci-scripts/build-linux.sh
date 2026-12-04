#!/bin/sh
set -eu
apk add --no-cache build-base patchelf curl pkgconf curl-dev curl-static libxml2-static openssl-dev openssl-libs-static \
  brotli-static libidn2-static libpsl-static libunistring-static nghttp2-static xz-static zlib-static zstd-static
sh .ci-scripts/install-ponyc.sh "$1" "$2"
export PATH="$HOME/.local/share/ponyup/bin:$PATH"
make musl build/listener-tests PONYCFLAGS="--cpu=$3"
build/listener-tests
exe=build/musl/zulip-mention-listener
case "$4" in
  x64) machine='Advanced Micro Devices X86-64' ;;
  arm64) machine='AArch64' ;;
esac
readelf -hW "$exe" > build/musl/header
grep -Eq "Machine: +$machine$" build/musl/header
strip --strip-debug "$exe"
readelf -lW "$exe" > build/musl/segments
readelf -dW "$exe" > build/musl/dynamic
if grep -w INTERP build/musl/segments || grep -w NEEDED build/musl/dynamic; then
  echo "The Linux executable requires a dynamic loader or shared library." >&2
  exit 1
fi
mkdir -p dist
cp LICENSE build/musl/LICENSE
tar -czf "dist/zulip-mention-listener-linux-$4-musl-ponyc-$2.tar.gz" -C build/musl zulip-mention-listener LICENSE
