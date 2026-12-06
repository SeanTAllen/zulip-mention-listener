#ifdef __APPLE__
#include <mach-o/dyld.h>
#else
#define _GNU_SOURCE
#endif
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv)
{
  char image[PATH_MAX], listener[PATH_MAX];
#ifdef __APPLE__
  uint32_t size = sizeof image;
  if (_NSGetExecutablePath(image, &size) != 0) return 1;
#else
  ssize_t size = readlink("/proc/self/exe", image, sizeof image);
  if (size < 0 || (size_t)size >= sizeof image) return 1;
  image[size] = 0;
#endif
  if (!realpath(image, listener)) return 1;
  char *base = strrchr(listener, '/');
  if (!base) return 1;
  ++base;
  int agy = strcmp(base, "zulip-agy") == 0;
  if (sizeof "zulip-mention-listener" > sizeof listener - (size_t)(base - listener)) return 1;
  strcpy(base, "zulip-mention-listener");

  struct sigaction action;
  if (sigaction(SIGPIPE, NULL, &action) < 0) return 1;
  char count[32];
  snprintf(count, sizeof count, "%d", argc - 1);
  char *args[8] = {listener, agy ? "--launch-agy" : "--launch-codex", count,
                    action.sa_handler == SIG_IGN ? "ignore" : "default", NULL};
  for (int i = 1; i < argc && i <= 3; ++i) {
    size_t length = strlen(argv[i]) + sizeof "arg=";
    args[i + 3] = malloc(length);
    if (!args[i + 3]) return 1;
    snprintf(args[i + 3], length, "arg=%s", argv[i]);
  }
  execv(listener, args);
  perror("Cannot start zulip-mention-listener");
  return 1;
}
