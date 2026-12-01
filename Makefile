.DEFAULT_GOAL := test

PONYC ?= ponyc
OPENSSL_MAJOR = $(firstword $(subst ., ,$(shell pkg-config --modversion openssl)))
PONY_FLAGS = -Dopenssl_$(OPENSSL_MAJOR).0.x -p "$(abspath build)"
NATIVE := $(patsubst native/%.c,build/%.o,$(wildcard native/*.c))
CORE := $(wildcard listener/*.pony)

.PHONY: build test contract acceptance clean

build: bin/zulip-mention-listener

bin/zulip-mention-listener: $(CORE) cmd/main.pony build/libzml.a Makefile
	$(PONYC) $(PONY_FLAGS) -o build -b zulip-mention-listener cmd
	patchelf --remove-rpath build/zulip-mention-listener
	mkdir -p bin
	mv build/zulip-mention-listener $@

build/libzml.a: $(NATIVE)
	$(AR) rcs $@ $^

build/%.o: native/%.c Makefile
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -O2 -Wall -Wextra -Werror $(shell pkg-config --cflags libcurl libxml-2.0 openssl) -c $< -o $@

build/listener-tests: $(CORE) build/libzml.a Makefile
	$(PONYC) $(PONY_FLAGS) -o build -b listener-tests listener
	patchelf --remove-rpath $@

test: build build/listener-tests
	build/listener-tests
	python3 -m unittest discover -s tests -v

contract:
	python3 -m unittest discover -s tests -p test_contract.py -v

acceptance:
	tests/acceptance.sh

clean:
	$(RM) $(NATIVE) build/libzml.a build/listener-tests build/zulip-mention-listener bin/zulip-mention-listener
	$(RM) build/listener-tests.*.bc build/zulip-mention-listener.*.bc
