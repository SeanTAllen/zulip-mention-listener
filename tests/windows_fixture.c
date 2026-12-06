#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdlib.h>
#include <wchar.h>
#include <wctype.h>

static BOOL WINAPI console_event(DWORD event)
{
  return event == CTRL_C_EVENT || event == CTRL_BREAK_EVENT;
}
int wmain(void)
{
  SetConsoleCtrlHandler(console_event, TRUE);
  wchar_t image[32768], python[32768];
  DWORD length = GetModuleFileNameW(NULL, image, _countof(image));
  if (!length || length >= _countof(image)) return 1;
  wchar_t *ext = wcsrchr(image, L'.');
  if (!ext || wcscpy_s(ext, _countof(image) - (ext - image), L".py")) return 1;
  if (_wsearchenv_s(L"python.exe", L"PATH", python, _countof(python)) || !python[0]) return 1;
  const wchar_t *tail = GetCommandLineW();
  BOOL quoted = FALSE;
  while (*tail && (quoted || !iswspace(*tail))) {
    if (*tail == L'"') quoted = !quoted;
    ++tail;
  }
  size_t size = wcslen(image) + wcslen(tail) + 32;
  wchar_t *line = calloc(size, sizeof *line);
  if (!line) return 1;
  swprintf_s(line, size, L"python.exe -I \"%ls\"%ls", image, tail);
  STARTUPINFOW si = {0};
  si.cb = sizeof si;
  PROCESS_INFORMATION pi;
  if (!CreateProcessW(python, line, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi)) return 1;
  free(line);
  if (GetEnvironmentVariableW(L"EOF_ENDPOINT", NULL, 0)) {
    CloseHandle(GetStdHandle(STD_OUTPUT_HANDLE));
    CloseHandle(GetStdHandle(STD_ERROR_HANDLE));
  }
  CloseHandle(pi.hThread);
  DWORD status;
  if (WaitForSingleObject(pi.hProcess, INFINITE) != WAIT_OBJECT_0 ||
      !GetExitCodeProcess(pi.hProcess, &status)) return 1;
  CloseHandle(pi.hProcess);
  return (int)status;
}
