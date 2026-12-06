#ifndef ZML_WINDOWS_SPAWN_H
#define ZML_WINDOWS_SPAWN_H
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdlib.h>

static inline wchar_t *zml_windows_wide(const char *text)
{
  int size = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, NULL, 0);
  if (!size) return NULL;
  wchar_t *out = calloc((size_t)size, sizeof(*out));
  if (out && MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, -1, out, size))
    return out;
  free(out);
  return NULL;
}

static HANDLE zml_windows_spawn(const wchar_t *exe, wchar_t *line, DWORD flags,
                                HANDLE input, HANDLE output, HANDLE error)
{
  STARTUPINFOEXW si = {0};
  HANDLE original[3] = {input, output, error}, handles[3] = {0};
  DWORD count = 0;
  HANDLE self = GetCurrentProcess();
  HANDLE result = NULL;
  BOOL initialized = FALSE;
  SIZE_T size = 0;
  si.StartupInfo.cb = sizeof si;
  si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
  HANDLE *std[3] = {&si.StartupInfo.hStdInput, &si.StartupInfo.hStdOutput,
                    &si.StartupInfo.hStdError};
  for (int i = 0; i < 3; ++i) {
    if (!original[i] || original[i] == INVALID_HANDLE_VALUE) continue;
    if (!DuplicateHandle(self, original[i], self, &handles[count],
                         0, TRUE, DUPLICATE_SAME_ACCESS)) goto finish;
    *std[i] = handles[count++];
  }
  if (count) {
    InitializeProcThreadAttributeList(NULL, 1, 0, &size);
    si.lpAttributeList = malloc(size);
    if (!si.lpAttributeList ||
        !InitializeProcThreadAttributeList(si.lpAttributeList, 1, 0, &size)) goto finish;
    initialized = TRUE;
    if (!UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                   handles, count * sizeof(HANDLE), NULL, NULL)) goto finish;
  }
  PROCESS_INFORMATION child;
  if (CreateProcessW(exe, line, NULL, NULL, count != 0, flags | EXTENDED_STARTUPINFO_PRESENT,
                     NULL, NULL, &si.StartupInfo, &child)) {
    CloseHandle(child.hThread);
    result = child.hProcess;
  }
finish:
  if (initialized) DeleteProcThreadAttributeList(si.lpAttributeList);
  free(si.lpAttributeList);
  for (DWORD i = 0; i < count; ++i) CloseHandle(handles[i]);
  return result;
}
#endif
