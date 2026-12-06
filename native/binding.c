#if defined(__APPLE__)
#define _DARWIN_C_SOURCE
#elif !defined(_WIN32)
#define _POSIX_C_SOURCE 200809L
#endif
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#include "../launch/windows_spawn.h"
#include <io.h>
#include <fcntl.h>
#include <sys/stat.h>
#else
#include <unistd.h>
#include <fcntl.h>
#include <sys/file.h>
#ifdef __APPLE__
#include <libproc.h>
#endif
#endif

int zml_binding_lock(int binding)
{
#ifdef _WIN32
  OVERLAPPED ov = {0};
  return LockFileEx((HANDLE)_get_osfhandle(binding), LOCKFILE_EXCLUSIVE_LOCK,
                    0, 1, 0, &ov) != 0;
#else
  int r;
  do { r = flock(binding, LOCK_EX); } while (r < 0 && errno == EINTR);
  return r == 0;
#endif
}

void zml_binding_unlock(int binding)
{
#ifdef _WIN32
  OVERLAPPED ov = {0};
  UnlockFileEx((HANDLE)_get_osfhandle(binding), 0, 1, 0, &ov);
#else
  flock(binding, LOCK_UN);
#endif
}

#if defined(_WIN32) || defined(__APPLE__)
int zml_process_birth(unsigned int pid, unsigned long long *stamp)
{
#ifdef _WIN32
  HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid);
  DWORD state;
  if (h) {
    state = WaitForSingleObject(h, 0);
  } else {
    DWORD error = GetLastError();
    if (error != ERROR_ACCESS_DENIED) return error == ERROR_INVALID_PARAMETER ? 0 : -1;
    h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!h) return GetLastError() == ERROR_INVALID_PARAMETER ? 0 : -1;
    DWORD code;
    if (!GetExitCodeProcess(h, &code)) state = WAIT_FAILED;
    else state = code == STILL_ACTIVE ? WAIT_TIMEOUT : WAIT_OBJECT_0;
  }
  FILETIME b, e, k, u;
  BOOL ok = state == WAIT_TIMEOUT && GetProcessTimes(h, &b, &e, &k, &u);
  CloseHandle(h);
  if (!ok) return state == WAIT_OBJECT_0 ? 0 : -1;
  *stamp = ((unsigned long long)b.dwHighDateTime << 32) | b.dwLowDateTime;
#else
  struct proc_bsdinfo info;
  errno = 0;
  if (proc_pidinfo((int)pid, PROC_PIDTBSDINFO, 0, &info, sizeof info) != sizeof info)
    return errno == ESRCH || errno == ENOENT ? 0 : -1;
  *stamp = info.pbi_start_tvsec * 1000000ULL + info.pbi_start_tvusec;
#endif
  return *stamp ? 1 : -1;
}
#endif

int zml_binding_open(const char *path)
{
#ifdef _WIN32
  wchar_t *wide = zml_windows_wide(path);
  if (!wide) return -1;
  int fd = _wopen(wide, _O_CREAT | _O_RDWR | _O_BINARY | _O_NOINHERIT,
                  _S_IREAD | _S_IWRITE);
  free(wide);
  return fd;
#else
  return open(path, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
#endif
}

#ifndef _WIN32
int zml_pipe_try_write(const char *line, unsigned int size)
{
  int flags = fcntl(STDOUT_FILENO, F_GETFL);
  if (flags < 0 || fcntl(STDOUT_FILENO, F_SETFL, flags | O_NONBLOCK) < 0) return -1;
  ssize_t n;
  do { n = write(STDOUT_FILENO, line, size); } while (n < 0 && errno == EINTR);
  if (n < 0 && errno == EPIPE) _exit(0);
  if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return 0;
  return n == (ssize_t)size ? 1 : -1;
}
#endif
