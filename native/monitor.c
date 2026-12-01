#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <pwd.h>
#include <signal.h>
#include <stdio.h>
#include <unistd.h>

static void interrupt(int signum)
{
  (void)signum;
  _exit(0);
}

void zml_handle_interrupt(void)
{
  signal(SIGINT, interrupt);
  signal(SIGPIPE, SIG_IGN);
}

static void *watch_stdout(void *unused)
{
  (void)unused;
  struct pollfd fd = { .fd = STDOUT_FILENO, .events = 0 };
  int result;
  do { result = poll(&fd, 1, -1); } while (result < 0 && errno == EINTR);
  _exit(result < 0 ? 1 : 0);
}

int zml_watch_stdout(void)
{
  pthread_t thread;
  int status = pthread_create(&thread, NULL, watch_stdout, NULL);
  if (status == 0) pthread_detach(thread);
  return status;
}

void zml_line(int diagnostic, const char *text)
{
  FILE *stream = diagnostic ? stderr : stdout;
  if (fprintf(stream, "%s\n", text) < 0 || fflush(stream) == EOF) {
    if (diagnostic) return;
    if (errno == EPIPE) _exit(0);
    fputs("Zulip mention listener stopped. Cannot write to standard output.\n", stderr);
    fflush(stderr);
    _exit(1);
  }
}

const char *zml_default_home(void)
{
  const struct passwd *user = getpwuid(getuid());
  return user ? user->pw_dir : NULL;
}
