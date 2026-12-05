#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>
#include <wctype.h>

static BOOL WINAPI console_event(DWORD event)
{
  return event == CTRL_C_EVENT || event == CTRL_BREAK_EVENT;
}

static int failure(const wchar_t *action)
{
  fwprintf(stderr, L"Cannot %ls (Windows error %lu).\n", action, GetLastError());
  return 1;
}

static BOOL find_python(wchar_t *result, size_t capacity)
{
  wchar_t *path = NULL;
  size_t length;
  if (_wdupenv_s(&path, &length, L"PATH") || !path) return FALSE;
  BOOL found = FALSE;
  wchar_t *context = NULL;
  for (wchar_t *dir = wcstok_s(path, L";", &context); dir;
       dir = wcstok_s(NULL, L";", &context)) {
    if (*dir == L'"') {
      size_t end = wcslen(dir) - 1;
      if (!end || dir[end] != L'"') continue;
      dir[end] = 0;
      ++dir;
    }
    if (!(dir[0] && dir[1] == L':' && (dir[2] == L'\\' || dir[2] == L'/')) &&
        wcsncmp(dir, L"\\\\", 2) != 0) continue;
    if (_snwprintf_s(result, capacity, _TRUNCATE, L"%ls\\python.exe", dir) < 0) continue;
    DWORD attrs = GetFileAttributesW(result);
    if (attrs != INVALID_FILE_ATTRIBUTES && !(attrs & FILE_ATTRIBUTE_DIRECTORY)) {
      found = TRUE;
      break;
    }
  }
  free(path);
  return found;
}

int wmain(void)
{
  wchar_t python[32768], script[32768];
  if (!find_python(python, _countof(python))) {
    fputws(L"Install Python 3.10 or later and put python.exe on PATH.\n", stderr);
    return 1;
  }
  DWORD len = GetModuleFileNameW(NULL, script, _countof(script));
  if (!len || len >= _countof(script)) return failure(L"locate the launcher");
  wchar_t *ext = wcsrchr(script, L'.');
  if (!ext || wcscpy_s(ext, _countof(script) - (ext - script), L".py"))
    return failure(L"locate the launcher script");

  /* Keep the caller's argument quoting when replacing the executable name. */
  const wchar_t *tail = GetCommandLineW();
  BOOL quoted = FALSE;
  while (*tail && (quoted || !iswspace(*tail))) {
    if (*tail == L'"') quoted = !quoted;
    ++tail;
  }
  size_t size = wcslen(python) + wcslen(script) + wcslen(tail) + 16;
  wchar_t *line = calloc(size, sizeof *line);
  if (!line) return 1;
  swprintf_s(line, size, L"\"%ls\" -I \"%ls\"%ls", python, script, tail);

  HANDLE job = CreateJobObjectW(NULL, NULL);
  JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {0};
  limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
  if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                       &limits, sizeof limits) ||
      !AssignProcessToJobObject(job, GetCurrentProcess()))
    return failure(L"supervise the launcher");
  if (!SetConsoleCtrlHandler(console_event, TRUE))
    return failure(L"install the console handler");
  STARTUPINFOW startup = {0};
  startup.cb = sizeof startup;
  PROCESS_INFORMATION child;
  if (!CreateProcessW(python, line, NULL, NULL, TRUE, 0, NULL, NULL, &startup, &child))
    return failure(L"start Python");
  free(line);
  CloseHandle(child.hThread);
  DWORD status;
  if (WaitForSingleObject(child.hProcess, INFINITE) != WAIT_OBJECT_0 ||
      !GetExitCodeProcess(child.hProcess, &status))
    return failure(L"wait for the launcher");
  CloseHandle(child.hProcess);
  /* Windows closes the job on process exit, including forced termination. */
  return (int)status;
}
