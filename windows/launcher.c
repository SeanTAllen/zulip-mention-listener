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

int wmain(int argc, wchar_t **argv)
{
  wchar_t python[32768], script[32768];

  DWORD len = GetModuleFileNameW(NULL, script, _countof(script));
  if (!len || len >= _countof(script)) return failure(L"locate the launcher");
  wchar_t *base = wcsrchr(script, L'\\');
  if (!base) return failure(L"locate the launcher directory");
  BOOL agy = _wcsicmp(base + 1, L"zulip-agy.exe") == 0;
  wchar_t *line;
  if (agy) {
    *++base = 0;
    if (swprintf_s(python, _countof(python), L"%lszulip-mention-listener.exe", script) < 0)
      return failure(L"locate the listener");
    for (int i = 1; i < argc && i <= 2; ++i) {
      wchar_t key[32];
      swprintf_s(key, _countof(key), L"ZML_AGY_ARG_%d", i - 1);
      if (!SetEnvironmentVariableW(key, argv[i])) return failure(L"pass the arguments");
    }
    size_t size = wcslen(python) + 48;
    line = calloc(size, sizeof *line);
    if (!line) return 1;
    swprintf_s(line, size, L"\"%ls\" --agy %d arg=", python, argc - 1);
  } else {
    if (!find_python(python, _countof(python))) {
      fputws(L"Install Python 3.10 or later and put python.exe on PATH.\n", stderr);
      return 1;
    }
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
    line = calloc(size, sizeof *line);
    if (!line) return 1;
    swprintf_s(line, size, L"\"%ls\" -I \"%ls\"%ls", python, script, tail);
  }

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
    return failure(L"start the launcher");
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
