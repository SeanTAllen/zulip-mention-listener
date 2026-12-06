.DEFAULT_GOAL := test

PONYC ?= ponyc
OPENSSL_MAJOR = $(firstword $(subst ., ,$(shell pkg-config --modversion openssl)))
PONY_FLAGS = $(PONYCFLAGS) -Dopenssl_$(OPENSSL_MAJOR).0.x -p "$(abspath build)"
NATIVE_CFLAGS ?= $(shell pkg-config --cflags libcurl libxml-2.0 openssl)
NATIVE := $(patsubst native/%.c,build/%.o,$(wildcard native/*.c))
CORE := $(wildcard listener/*.pony)

.PHONY: build test contract acceptance clean

build: bin/zulip-mention-listener bin/zulip-agy bin/zulip-enroll

bin/zulip-mention-listener: $(CORE) $(wildcard cmd/*.pony) build/libzml.a Makefile
	$(PONYC) $(PONY_FLAGS) -o build -b zulip-mention-listener cmd
ifeq ($(shell uname -s),Linux)
	patchelf --remove-rpath build/zulip-mention-listener
endif
	mkdir -p bin
	mv build/zulip-mention-listener $@

build/libzml.a: $(NATIVE)
	$(AR) rcs $@ $^

build/%.o: native/%.c Makefile
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -O2 -Wall -Wextra -Werror $(NATIVE_CFLAGS) -c $< -o $@

build/listener-tests: $(CORE) build/libzml.a Makefile
	$(PONYC) $(PONY_FLAGS) -o build -b listener-tests listener
ifeq ($(shell uname -s),Linux)
	patchelf --remove-rpath $@
endif

test: build build/listener-tests
	build/listener-tests
	python3 -m unittest discover -s tests -v

contract:
	python3 -m unittest discover -s tests -p test_contract.py -v

acceptance:
	tests/acceptance.sh

clean:
	$(RM) $(NATIVE) build/libzml.a build/listener-tests build/zulip-mention-listener bin/zulip-mention-listener bin/zulip-agy bin/zulip-codex bin/zulip-enroll
	$(RM) -r build/musl
	$(RM) build/listener-tests.*.bc build/zulip-mention-listener.*.bc

.PHONY: musl
musl: build/musl/zulip-mention-listener build/musl/zulip-agy build/musl/zulip-enroll

build/musl/libzml.a: $(NATIVE)
	mkdir -p build/musl
	$(CC) -r -nostdlib -static -flinker-output=nolto-rel -o build/musl/native.o $^ $(shell pkg-config --static --libs libcurl libxml-2.0 openssl)
	$(AR) rcs $@ build/musl/native.o

build/musl/zulip-mention-listener: $(CORE) $(wildcard cmd/*.pony) build/musl/libzml.a Makefile
	$(PONYC) $(PONY_FLAGS) --static -L "$(abspath build/musl)" -o build/musl -b zulip-mention-listener cmd

.PHONY: lint
lint:
	pony-lint .

bin/zulip-codex: launch/posix.c Makefile
	mkdir -p bin
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -O2 -Wall -Wextra -Werror $< -o $@

bin/zulip-agy bin/zulip-enroll: bin/zulip-codex
	cp $< $@

build/musl/zulip-codex: launch/posix.c Makefile
	mkdir -p build/musl
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -O2 -Wall -Wextra -Werror -static $< -o $@

build/musl/zulip-agy build/musl/zulip-enroll: build/musl/zulip-codex
	cp $< $@
