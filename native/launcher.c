#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#include <crt_externs.h>
#define child_environment (*_NSGetEnviron())
#else
extern char **environ;
#define child_environment environ
#endif
#include <dirent.h>
#include <errno.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <sys/stat.h>
#include <unistd.h>

/* Only the foreground TUI inherits the caller's extra descriptors. */
static int private_spawn(pid_t *pid, const char *exe, char *const argv[],
                         posix_spawn_file_actions_t *io, int reader, int writer)
{
#ifdef __APPLE__
  int err = 0;
  int flags = fcntl(2, F_GETFD);
  if (reader != 2 && writer != 2 && flags >= 0 && !(flags & FD_CLOEXEC))
    err = posix_spawn_file_actions_addinherit_np(io, 2);
  if (err) return err;
  posix_spawnattr_t attr;
  err = posix_spawnattr_init(&attr);
  if (err) return err;
  err = posix_spawnattr_setflags(&attr, POSIX_SPAWN_CLOEXEC_DEFAULT);
  if (!err) err = posix_spawn(pid, exe, io, &attr, argv, child_environment);
  posix_spawnattr_destroy(&attr);
#else
  DIR *fds = opendir("/proc/self/fd");
  if (!fds) return errno;
  int err = 0;
  while (!err) {
    errno = 0;
    struct dirent *entry = readdir(fds);
    if (!entry) { err = errno; break; }
    char *end;
    long fd = strtol(entry->d_name, &end, 10);
    if (*end || fd < 3 || fd == reader || fd == writer || fd == dirfd(fds)) continue;
    int flags;
    do { flags = fcntl((int)fd, F_GETFD); } while (flags < 0 && errno == EINTR);
    if (flags < 0) {
      if (errno != EBADF) err = errno;
    } else if (!(flags & FD_CLOEXEC)) {
      err = posix_spawn_file_actions_addclose(io, (int)fd);
    }
  }
  closedir(fds);
  if (!err) err = posix_spawn(pid, exe, io, NULL, argv, child_environment);
#endif
  return err;
}

int zml_launch_pipe(const char *exe, char *const argv[], int *child)
{
  int fd[2];
  if (pipe(fd) < 0) return -1;
  pid_t pid;
  posix_spawn_file_actions_t io;
  int err = posix_spawn_file_actions_init(&io);
  if (!err) {
    err = posix_spawn_file_actions_addclose(&io, fd[0]);
    if (!err) err = posix_spawn_file_actions_adddup2(&io, fd[1], 1);
    if (!err && fd[1] != 1) err = posix_spawn_file_actions_addclose(&io, fd[1]);
    if (!err) err = posix_spawn_file_actions_addopen(&io, 0, "/dev/null", O_RDONLY, 0);
    if (!err) err = private_spawn(&pid, exe, argv, &io, fd[0], fd[1]);
    posix_spawn_file_actions_destroy(&io);
  }
  close(fd[1]);
  if (err || fcntl(fd[0], F_SETFL, O_NONBLOCK) < 0) { close(fd[0]); return -1; }
  if (child) *child = pid;
  return fd[0];
}

int zml_server_spawn(const char *exe, char *const argv[])
{
  pid_t pid;
  posix_spawn_file_actions_t io;
  if (signal(SIGCHLD, SIG_DFL) == SIG_ERR || posix_spawn_file_actions_init(&io)) return -1;
  int err = posix_spawn_file_actions_addopen(&io, 0, "/dev/null", O_RDONLY, 0);
  if (!err) err = posix_spawn_file_actions_addopen(&io, 1, "/dev/null", O_WRONLY, 0);
  if (!err) err = private_spawn(&pid, exe, argv, &io, -1, -1);
  posix_spawn_file_actions_destroy(&io);
  return err ? -1 : (int)pid;
}

int zml_server_exited(int pid)
{
  int status;
  pid_t result;
  do { result = waitpid(pid, &status, WNOHANG); } while (result < 0 && errno == EINTR);
  return result != 0;
}

void zml_wait_server(int server, int observer)
{
  while (1) {
    int status;
    pid_t child = waitpid(-1, &status, 0);
    if (child == observer || (child < 0 && errno == EINTR)) continue;
    if (child == server || child < 0) return;
  }
}

ssize_t zml_launch_read(int fd, void *data, size_t capacity)
{
  ssize_t n = read(fd, data, capacity);
  if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) return 0;
  return n > 0 ? n : -1;
}

int zml_launch_exec(const char *exe, char *const argv[], int ignore_pipe)
{
  if (signal(SIGPIPE, ignore_pipe ? SIG_IGN : SIG_DFL) == SIG_ERR) return -1;
  return execv(exe, argv);
}

int zml_is_socket(const char *path)
{
  struct stat st;
  return stat(path, &st) == 0 && S_ISSOCK(st.st_mode);
}
#else
#include "../launch/windows_spawn.h"
#include <fcntl.h>
#include <io.h>
#include <stdint.h>
#include <stdlib.h>

static BOOL WINAPI keep_console(DWORD event)
{
  return event == CTRL_C_EVENT || event == CTRL_BREAK_EVENT;
}

static HANDLE start(const char *exe, const char *line, DWORD flags,
                    HANDLE input, HANDLE output, HANDLE error)
{
  wchar_t *path = zml_windows_wide(exe), *cmd = zml_windows_wide(line);
  HANDLE child = path && cmd ? zml_windows_spawn(path, cmd, flags, input, output, error) : NULL;
  free(path);
  free(cmd);
  return child;
}

int zml_codex_console(void)
{
  return SetConsoleCtrlHandler(keep_console, TRUE) != 0;
}

int zml_launch_hidden(const char *exe, const char *line, int merged)
{
  HANDLE reader, writer;
  if (!CreatePipe(&reader, &writer, NULL, 0)) return -1;
  HANDLE input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             NULL, OPEN_EXISTING, 0, NULL);
  HANDLE child = NULL;
  if (input != INVALID_HANDLE_VALUE) {
    child = start(exe, line, CREATE_NO_WINDOW, input, writer,
                  merged ? writer : GetStdHandle(STD_ERROR_HANDLE));
    CloseHandle(input);
  }
  CloseHandle(writer);
  if (!child) { CloseHandle(reader); return -1; }
  CloseHandle(child);
  int fd = _open_osfhandle((intptr_t)reader, _O_RDONLY | _O_BINARY);
  if (fd < 0) CloseHandle(reader);
  return fd;
}

intptr_t zml_launch_read(int fd, void *data, size_t capacity)
{
  DWORD available;
  HANDLE pipe = (HANDLE)_get_osfhandle(fd);
  if (!PeekNamedPipe(pipe, NULL, 0, NULL, &available, NULL)) return -1;
  if (!available) return 0;
  DWORD count = 0;
  if (available > capacity) available = (DWORD)capacity;
  return ReadFile(pipe, data, available, &count, NULL) && count ? (intptr_t)count : -1;
}

int zml_launch_console(const char *exe, const char *line)
{
  HANDLE child = start(exe, line, 0, GetStdHandle(STD_INPUT_HANDLE),
                       GetStdHandle(STD_OUTPUT_HANDLE), GetStdHandle(STD_ERROR_HANDLE));
  if (!child) return 1;
  DWORD status = 1;
  if (WaitForSingleObject(child, INFINITE) == WAIT_OBJECT_0)
    GetExitCodeProcess(child, &status);
  CloseHandle(child);
  return (int)status;
}
#endif
