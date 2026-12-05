#ifdef _WIN32
#define WIN32_NO_STATUS
#include <windows.h>
#undef WIN32_NO_STATUS
#include <ntstatus.h>
#include <winternl.h>
#include <process.h>
#include <stdlib.h>

static BOOL WINAPI interrupt(DWORD event)
{
  if (event != CTRL_C_EVENT && event != CTRL_BREAK_EVENT) return FALSE;
  _exit(0);
}

void zml_handle_interrupt(void)
{
  SetConsoleCtrlHandler(interrupt, TRUE);
}

const char *zml_default_home(void)
{
  return getenv("USERPROFILE");
}

/* winternl.h omits FILE_PIPE_LOCAL_INFORMATION from the public SDK. */
NTSYSAPI NTSTATUS NTAPI NtQueryInformationFile(HANDLE, PIO_STATUS_BLOCK,
  PVOID, ULONG, FILE_INFORMATION_CLASS);

struct pipe_local_information {
  ULONG type, configuration, maximum_instances, current_instances;
  ULONG inbound_quota, read_available, outbound_quota, write_available;
  ULONG state, end;
};

enum { FilePipeLocalInformationClass = 24, PipeDisconnected = 1, PipeConnected = 3, PipeClosing = 4 };

static int pipe_connected(HANDLE handle)
{
  IO_STATUS_BLOCK result;
  struct pipe_local_information pipe;
  NTSTATUS status = NtQueryInformationFile(handle, &result, &pipe,
    sizeof(pipe), (FILE_INFORMATION_CLASS)FilePipeLocalInformationClass);
  if (status == STATUS_PIPE_DISCONNECTED || status == STATUS_PIPE_CLOSING ||
      status == STATUS_PIPE_BROKEN) return 0;
  if (status < 0) return -1;
  return pipe.state != PipeDisconnected && pipe.state != PipeClosing;
}

int zml_pipe_has_room(size_t size)
{
  HANDLE handle = GetStdHandle(STD_OUTPUT_HANDLE);
  if (GetFileType(handle) != FILE_TYPE_PIPE) return 1;
  IO_STATUS_BLOCK result;
  struct pipe_local_information pipe;
  NTSTATUS status = NtQueryInformationFile(handle, &result, &pipe,
    sizeof(pipe), (FILE_INFORMATION_CLASS)FilePipeLocalInformationClass);
  if (status < 0 || pipe.state != PipeConnected) return 1;
  if (pipe.outbound_quota && size > pipe.outbound_quota) return -1;
  return pipe.write_available >= size;
}

static unsigned __stdcall watch_stdout(void *handle)
{
  for (;;) {
    Sleep(200);
    int connected = pipe_connected(handle);
    if (connected <= 0) _exit(connected < 0 ? 1 : 0);
  }
}

int zml_watch_stdout(void)
{
  HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
  if (out == NULL || out == INVALID_HANDLE_VALUE) return -1;
  if (GetFileType(out) != FILE_TYPE_PIPE) return 0;
  int connected = pipe_connected(out);
  if (connected < 0) return -1;
  if (!connected) _exit(0);
  uintptr_t thread = _beginthreadex(NULL, 0, watch_stdout, out, 0, NULL);
  if (!thread) return -1;
  CloseHandle((HANDLE)thread);
  return 0;
}
#endif
