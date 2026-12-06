#if defined(__APPLE__)
#define _DARWIN_C_SOURCE
#elif !defined(_WIN32)
#define _POSIX_C_SOURCE 200809L
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#include <sys/stat.h>
#include "../launch/windows_spawn.h"

static BOOL WINAPI stop_agy(DWORD event)
{
  if (event != CTRL_C_EVENT && event != CTRL_BREAK_EVENT) return FALSE;
  ExitProcess(1);
}

void zml_agy_signals(void)
{
  SetConsoleCtrlHandler(stop_agy, TRUE);
}

int zml_agy_lock(const char *path)
{
  int fd = _open(path, _O_CREAT | _O_RDWR | _O_BINARY | _O_NOINHERIT,
                 _S_IREAD | _S_IWRITE);
  if (fd < 0) return -1;
  HANDLE file = (HANDLE)_get_osfhandle(fd);
  BY_HANDLE_FILE_INFORMATION info;
  if (!GetFileInformationByHandle(file, &info)) return -1;
  wchar_t name[96];
  swprintf_s(name, 96, L"Local\\ZulipAgy-%08lx-%08lx%08lx",
             info.dwVolumeSerialNumber, info.nFileIndexHigh, info.nFileIndexLow);
  /* A named job survives its last handle until its last process exits.
     A replacement must wait for the old enrollment and sender to stop. */
  HANDLE job = CreateJobObjectW(NULL, name);
  if (!job) return -1;
  if (GetLastError() == ERROR_ALREADY_EXISTS) return 0;
  JOBOBJECT_EXTENDED_LIMIT_INFORMATION limit = {0};
  limit.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
  if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limit, sizeof limit) ||
      !AssignProcessToJobObject(job, GetCurrentProcess())) return -1;
  OVERLAPPED offset = {0};
  if (LockFileEx(file,
      LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &offset))
    return 1;
  DWORD error = GetLastError();
  _close(fd);
  return error == ERROR_LOCK_VIOLATION ? 0 : -1;
}

#else
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>

#ifdef __APPLE__
#include <sys/event.h>
#include <crt_externs.h>
#define child_environment (*_NSGetEnviron())
#else
#include <poll.h>
#include <sys/syscall.h>
extern char **environ;
#define child_environment environ
#endif

static int conversation_lock = -1;

int zml_agy_lock(const char *path)
{
  int fd = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
  if (fd < 0) return -1;
  if (flock(fd, LOCK_EX | LOCK_NB) == 0) {
    conversation_lock = fd;
    return 1;
  }
  int error = errno;
  close(fd);
  return error == EWOULDBLOCK ? 0 : -1;
}

static void stop_daemon(int sig)
{
  (void)sig;
  _exit(1);
}

void zml_agy_signals(void)
{
  signal(SIGHUP, stop_daemon);
  signal(SIGINT, stop_daemon);
  signal(SIGTERM, stop_daemon);
}

/* Map the standard streams and the lock before the Pony runtime starts.
   The process package only passes the three standard streams to a child. */
int zml_guard_spawn(const char *path, char *const argv[], int *output)
{
  int pipefd[2];
  if (signal(SIGCHLD, SIG_DFL) == SIG_ERR || pipe(pipefd) < 0) return -1;
  posix_spawn_file_actions_t io;
  pid_t pid = -1;
  int err = posix_spawn_file_actions_init(&io);
  if (!err) {
    err = posix_spawn_file_actions_addclose(&io, pipefd[0]);
    if (!err) err = posix_spawn_file_actions_adddup2(&io, pipefd[1], 1);
    if (!err && pipefd[1] != 1)
      err = posix_spawn_file_actions_addclose(&io, pipefd[1]);
    /* The guard holds the same flock until it has stopped the helper group. */
    if (!err) err = posix_spawn_file_actions_adddup2(&io, conversation_lock, 3);
    if (!err) err = posix_spawn(&pid, path, &io, NULL, argv, child_environment);
    if (err) pid = -1;
    posix_spawn_file_actions_destroy(&io);
  }
  close(pipefd[1]);
  if (pid < 0) close(pipefd[0]);
  else *output = pipefd[0];
  if (err) errno = err;
  return (int)pid;
}

int zml_guard_init(int owner)
{
  if (setsid() < 0 || getppid() != owner ||
      fcntl(3, F_SETFD, FD_CLOEXEC) < 0) return -1;
  return signal(SIGCHLD, SIG_DFL) == SIG_ERR ? -1 : 0;
}

int zml_group_spawn(const char *path, char *const argv[], int quiet)
{
  posix_spawnattr_t attr;
  posix_spawn_file_actions_t io;
  int err = posix_spawnattr_init(&attr);
  if (err) { errno = err; return -1; }
  err = posix_spawn_file_actions_init(&io);
  if (err) {
    posix_spawnattr_destroy(&attr);
    errno = err;
    return -1;
  }
  err = posix_spawnattr_setpgroup(&attr, 0);
  short flags = POSIX_SPAWN_SETPGROUP;
#ifdef __APPLE__
  flags |= POSIX_SPAWN_CLOEXEC_DEFAULT;
  if (!quiet) {
    for (int fd = 0; !err && fd <= 2; fd++) {
      int status = fcntl(fd, F_GETFD);
      if (status >= 0 && !(status & FD_CLOEXEC))
        err = posix_spawn_file_actions_addinherit_np(&io, fd);
    }
  }
#endif
  if (!err) err = posix_spawnattr_setflags(&attr, flags);
  if (quiet) {
    for (int i = 0; !err && i <= 2; i++)
      err = posix_spawn_file_actions_addopen(&io, i, "/dev/null",
                                             i ? O_WRONLY : O_RDONLY, 0);
  }
  pid_t pid = -1;
  if (!err) err = posix_spawn(&pid, path, &io, &attr, argv, child_environment);
  posix_spawn_file_actions_destroy(&io);
  posix_spawnattr_destroy(&attr);
  if (err) { errno = err; return -1; }
  return (int)pid;
}

static int enroll_tty = -1;
static pid_t original_foreground = -1;
static struct termios original_termios;
static int have_termios;

static int foreground(int fd, pid_t group)
{
  sigset_t mask, previous;
  sigemptyset(&mask);
  sigaddset(&mask, SIGTTOU);
  if (sigprocmask(SIG_BLOCK, &mask, &previous) < 0) return -1;
  int result = tcsetpgrp(fd, group);
  sigprocmask(SIG_SETMASK, &previous, NULL);
  return result;
}

int zml_enroll_spawn(const char *path, char *const argv[], int interactive)
{
  if (interactive) {
    enroll_tty = open("/dev/tty", O_RDWR | O_CLOEXEC | O_NOCTTY);
    if (enroll_tty >= 0) {
      original_foreground = tcgetpgrp(enroll_tty);
      have_termios = tcgetattr(enroll_tty, &original_termios) == 0;
    }
  }
  int pid = zml_group_spawn(path, argv, 0);
  if (pid > 0 && original_foreground == getpgrp()) {
    if (foreground(enroll_tty, pid) < 0) {
      kill(-pid, SIGKILL);
      while (waitpid(pid, NULL, 0) < 0 && errno == EINTR) {}
      pid = -1;
    } else {
      /* A tty read before the foreground transfer can stop the new group. */
      kill(-pid, SIGCONT);
    }
  }
  return pid;
}

static int guard_pipe[2] = {-1, -1};

static void interrupt_guard(int sig)
{
  int saved = errno;
  char byte = (char)sig;
  ssize_t result;
  do { result = write(guard_pipe[1], &byte, 1); } while (result < 0 && errno == EINTR);
  errno = saved;
}

int zml_guard_signals(void)
{
  if (pipe(guard_pipe) < 0) return -1;
  for (int i = 0; i < 2; ++i)
    if (fcntl(guard_pipe[i], F_SETFD, FD_CLOEXEC) < 0 ||
        fcntl(guard_pipe[i], F_SETFL, O_NONBLOCK) < 0) return -1;
  struct sigaction action = {0};
  action.sa_handler = interrupt_guard;
  sigemptyset(&action.sa_mask);
  if (sigaction(SIGHUP, &action, NULL) < 0 ||
      sigaction(SIGINT, &action, NULL) < 0 ||
      sigaction(SIGTERM, &action, NULL) < 0) return -1;
  sigset_t signals;
  sigemptyset(&signals);
  sigaddset(&signals, SIGHUP);
  sigaddset(&signals, SIGINT);
  sigaddset(&signals, SIGTERM);
  if (sigprocmask(SIG_UNBLOCK, &signals, NULL) < 0) return -1;
  return signal(SIGCHLD, SIG_DFL) == SIG_ERR ? -1 : 0;
}

int zml_wait_owner_or_child(int owner, int pid, int timeout_ms)
{
  int result = -1;
  if (getppid() != owner) return -1;
#ifdef __APPLE__
  int queue = kqueue();
  if (queue < 0) return -1;
  struct kevent subscriptions[3], event;
  int count = 2;
  if (guard_pipe[0] >= 0) {
    EV_SET(&subscriptions[2], (uintptr_t)guard_pipe[0], EVFILT_READ, EV_ADD, 0, 0, NULL);
    count++;
  }
  EV_SET(&subscriptions[0], (uintptr_t)owner, EVFILT_PROC, EV_ADD, NOTE_EXIT, 0, NULL);
  EV_SET(&subscriptions[1], (uintptr_t)pid, EVFILT_PROC, EV_ADD, NOTE_EXIT, 0, NULL);
  struct timespec deadline = {timeout_ms / 1000, (timeout_ms % 1000) * 1000000L};
  if (kevent(queue, subscriptions, count, NULL, 0, NULL) == 0 && getppid() == owner) {
    int n = kevent(queue, NULL, 0, &event, 1, timeout_ms < 0 ? NULL : &deadline);
    if (n == 1 && !(event.flags & EV_ERROR) && event.filter == EVFILT_PROC && event.ident == (uintptr_t)pid)
      result = 1;
    else if (n == 0) result = 0;
  } else if (errno == ESRCH && getppid() == owner) {
    /* kqueue may reject a process that exited before registration. */
    siginfo_t child = {0};
    if (waitid(P_PID, (id_t)pid, &child, WEXITED | WNOHANG | WNOWAIT) == 0 &&
        child.si_pid == pid) result = 1;
  }
  close(queue);
#else
  struct pollfd fds[3] = {
    {(int)syscall(SYS_pidfd_open, owner, 0), POLLIN, 0},
    {(int)syscall(SYS_pidfd_open, pid, 0), POLLIN, 0},
    {guard_pipe[0], POLLIN, 0}
  };
  if (fds[0].fd >= 0 && fds[1].fd >= 0 && getppid() == owner) {
    int count = poll(fds, 3, timeout_ms);
    if (count == 0) result = 0;
    else if (count > 0 && fds[1].revents == POLLIN && !fds[0].revents && !fds[2].revents)
      result = 1;
  }
  if (fds[0].fd >= 0) close(fds[0].fd);
  if (fds[1].fd >= 0) close(fds[1].fd);
#endif
  return result;
}

int zml_child_status(int pid)
{
  int status;
  pid_t result;
  do { result = waitpid(pid, &status, 0); } while (result < 0 && errno == EINTR);
  if (result < 0) return 1;
  return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}

int zml_enroll_reap(int pid)
{
  kill(-pid, SIGKILL);
  if (enroll_tty >= 0) {
    if (original_foreground > 0 && tcgetpgrp(enroll_tty) == pid &&
        foreground(enroll_tty, original_foreground) == 0 && have_termios)
      tcsetattr(enroll_tty, TCSANOW, &original_termios);
    close(enroll_tty);
  }
  return zml_child_status(pid);
}

void zml_group_term(int pid)
{
  kill(-pid, SIGTERM);
}

int zml_group_reap(int pid)
{
  /* SIGCHLD has its default disposition. No other code reaps this leader. */
  kill(-pid, SIGKILL);
  return zml_child_status(pid);
}
#endif

#ifdef _WIN32
int zml_win_run(const char *path, const char *line, DWORD owner,
                uintptr_t input, DWORD timeout_ms)
{
  /* A per-command job closes the descendants' pipes even when their parent
     exits successfully. The launcher's outer job covers death of the guard. */
  HANDLE job = CreateJobObjectW(NULL, NULL);
  JOBOBJECT_EXTENDED_LIMIT_INFORMATION limit = {0};
  limit.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
  if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation,
          &limit, sizeof limit) || !AssignProcessToJobObject(job, GetCurrentProcess()))
    return 1;

  HANDLE parent = OpenProcess(PROCESS_DUP_HANDLE | SYNCHRONIZE, FALSE, owner);
  if (!parent) return 1;
  SECURITY_ATTRIBUTES sa = {sizeof(sa), NULL, TRUE};
  HANDLE null = CreateFileW(L"NUL", GENERIC_READ | GENERIC_WRITE,
      FILE_SHARE_READ | FILE_SHARE_WRITE, &sa, OPEN_EXISTING, 0, NULL);
  if (null == INVALID_HANDLE_VALUE) return 1;
  STARTUPINFOW si = {0};
  si.cb = sizeof si;
  si.dwFlags = STARTF_USESTDHANDLES;
  si.hStdInput = si.hStdOutput = si.hStdError = null;
  if (input == (uintptr_t)-3) {
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
  } else if (timeout_ms == INFINITE) {
    if (input == (uintptr_t)-2) {
      si.hStdInput = CreateFileW(L"CONIN$", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                 &sa, OPEN_EXISTING, 0, NULL);
      if (si.hStdInput == INVALID_HANDLE_VALUE) return 1;
    } else if (input && input != (uintptr_t)INVALID_HANDLE_VALUE &&
        !DuplicateHandle(parent, (HANDLE)input, GetCurrentProcess(),
                         &si.hStdInput, 0, TRUE, DUPLICATE_SAME_ACCESS)) return 1;
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
  }
  wchar_t *exe = zml_windows_wide(path), *cmd = zml_windows_wide(line);
  HANDLE child = exe && cmd ? zml_windows_spawn(exe, cmd, 0, si.hStdInput,
                                                 si.hStdOutput, si.hStdError) : NULL;
  free(exe);
  free(cmd);
  if (!child) return 1;
  HANDLE handles[] = {parent, child};
  DWORD status = 1;
  DWORD event = WaitForMultipleObjects(2, handles, FALSE, timeout_ms);
  if (event == WAIT_OBJECT_0 + 1) {
    GetExitCodeProcess(child, &status);
    if (input == (uintptr_t)-3 && status) status = 1;
  }
  else if (event == WAIT_TIMEOUT) status = 124;
  CloseHandle(child);
  CloseHandle(parent);
  CloseHandle(null);
  return (int)status;
}
#endif
