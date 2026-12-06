#include "windows_spawn.h"
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

static BOOL WINAPI console_event(DWORD event)
{
  return event == CTRL_C_EVENT || event == CTRL_BREAK_EVENT;
}

static int failure(const wchar_t *action)
{
  fwprintf(stderr, L"Cannot %ls (Windows error %lu).\n", action, GetLastError());
  return 1;
}

static BOOL save_mode(HANDLE handle, const wchar_t *key)
{
  DWORD mode;
  wchar_t text[16] = L"-";
  if (GetConsoleMode(handle, &mode))
    swprintf_s(text, _countof(text), L"%lu", mode);
  return SetEnvironmentVariableW(key, text);
}

int wmain(int argc, wchar_t **argv)
{
  wchar_t listener[32768], line[32768];
  DWORD len = GetModuleFileNameW(NULL, listener, _countof(listener));
  if (!len || len >= _countof(listener)) return failure(L"locate the launcher");
  wchar_t *base = wcsrchr(listener, L'\\');
  if (!base) return failure(L"locate the launcher directory");
  ++base;
  const wchar_t *mode = _wcsicmp(base, L"zulip-agy.exe") == 0 ? L"agy" :
    _wcsicmp(base, L"zulip-enroll.exe") == 0 ? L"enroll" : L"codex";
  if (wcscpy_s(base, _countof(listener) - (base - listener), L"zulip-mention-listener.exe"))
    return failure(L"locate the listener");
  for (int i = 1; i < argc; ++i) {
    wchar_t key[32];
    swprintf_s(key, _countof(key), L"ZML_LAUNCH_ARG_%d", i);
    if (!SetEnvironmentVariableW(key, argv[i])) return failure(L"pass the arguments");
  }
  if (swprintf_s(line, _countof(line), L"\"%ls\" --launch-%ls %d",
                 listener, mode, argc - 1) < 0) return 1;
  HANDLE job = CreateJobObjectW(NULL, NULL);
  JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {0};
  limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
  if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                       &limits, sizeof limits) ||
      !AssignProcessToJobObject(job, GetCurrentProcess()))
    return failure(L"supervise the launcher");
  if (!SetConsoleCtrlHandler(console_event, TRUE))
    return failure(L"install the console handler");
  HANDLE output = GetStdHandle(STD_OUTPUT_HANDLE), error = GetStdHandle(STD_ERROR_HANDLE);
  if (!save_mode(output, L"ZML_LAUNCH_OUTPUT_MODE") ||
      !save_mode(error, L"ZML_LAUNCH_ERROR_MODE")) return failure(L"pass console modes");
  HANDLE child = zml_windows_spawn(listener, line, 0, GetStdHandle(STD_INPUT_HANDLE),
                                   output, error);
  if (!child) return failure(L"start the launcher");
  DWORD status;
  if (WaitForSingleObject(child, INFINITE) != WAIT_OBJECT_0 ||
      !GetExitCodeProcess(child, &status))
    return failure(L"wait for the launcher");
  CloseHandle(child);
  /* Windows closes the job on process exit, including forced termination. */
  return (int)status;
}
