#ifndef _WIN32
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _POSIX_C_SOURCE 200809L
#endif
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <sys/file.h>
#include <string.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

#ifdef __APPLE__
#include <membership.h>
#include <sys/acl.h>
#include <uuid/uuid.h>

static int private_acl_ok(const char *path, int secret)
{
  acl_t acl = acl_get_link_np(path, ACL_TYPE_EXTENDED);
  if (!acl) return errno == ENOENT;
  acl_permset_mask_t rights = ACL_WRITE_DATA | ACL_APPEND_DATA | ACL_DELETE |
    ACL_DELETE_CHILD | ACL_WRITE_ATTRIBUTES | ACL_WRITE_EXTATTRIBUTES |
    ACL_WRITE_SECURITY | ACL_CHANGE_OWNER;

  uuid_t user, root;
  int ok = !mbr_uid_to_uuid(geteuid(), user) && !mbr_uid_to_uuid(0, root);
  acl_entry_t entry;
  for (int next = ACL_FIRST_ENTRY; ok && acl_get_entry(acl, next, &entry) == 0;
       next = ACL_NEXT_ENTRY) {
    acl_tag_t tag;
    acl_permset_mask_t permissions;
    if (acl_get_tag_type(entry, &tag) || acl_get_permset_mask_np(entry, &permissions))
      { ok = 0; break; }
    acl_flagset_t flags;
    if (acl_get_flagset_np(entry, &flags)) { ok = 0; break; }
    int inherited = acl_get_flag_np(flags, ACL_ENTRY_FILE_INHERIT) ||
      acl_get_flag_np(flags, ACL_ENTRY_DIRECTORY_INHERIT);
    if (tag == ACL_EXTENDED_ALLOW && ((permissions & rights) ||
        ((secret || inherited) && (permissions & ACL_READ_DATA)))) {
      unsigned char *who = acl_get_qualifier(entry);
      ok = who && (!uuid_compare(who, user) || !uuid_compare(who, root));
      if (who) acl_free(who);
    }
  }
  acl_free(acl);
  return ok;
}
#else
static int private_acl_ok(const char *path, int secret)
{
  (void)path;
  (void)secret;
  return 1;
}
#endif

int zml_enroll_ancestry(const char *path)
{
  char *dirs = strdup(path);
  if (!dirs || dirs[0] != '/') { free(dirs); return 0; }
  int ok = 1;
  struct stat st;
  for (char *end = dirs + strlen(dirs); ok && end > dirs; end = strrchr(dirs, '/')) {
    *end = 0;
    if (!dirs[0]) break;
    if (lstat(dirs, &st) || !S_ISDIR(st.st_mode) ||
        (st.st_uid != geteuid() && st.st_uid != 0) || !private_acl_ok(dirs, 0))
      ok = 0;
    else if ((st.st_mode & 0022) && !(st.st_mode & 01000)) ok = 0;
  }
  free(dirs);
  return ok;
}

static int sync_dir(const char *path)
{
  int fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  if (fd < 0) return 0;
  int ok = fsync(fd) == 0;
  close(fd);
  return ok;
}

int zml_enroll_dir(const char *path, const char *parent)
{
  struct stat st;
  if (mkdir(path, 0700) < 0 && errno != EEXIST) return 0;
  return lstat(path, &st) == 0 && S_ISDIR(st.st_mode) &&
    st.st_uid == geteuid() && !(st.st_mode & 0022) && private_acl_ok(path, 0) && sync_dir(parent);
}

int zml_enroll_new_dir(const char *path)
{
  return mkdir(path, 0700) == 0;
}

void zml_enroll_remove_dir(const char *path)
{
  rmdir(path);
}

int zml_enroll_stat(const char *path, int secret)
{
  struct stat st;
  if (lstat(path, &st) != 0) return errno == ENOENT ? 0 : -1;
  if (st.st_uid != geteuid() || (st.st_mode & (secret ? 0077 : 0022))) return -1;
  if (!private_acl_ok(path, secret)) return -1;
  if (S_ISDIR(st.st_mode)) return 2;
  return S_ISREG(st.st_mode) ? 1 : -1;
}

int zml_enroll_lock(const char *path)
{
  int fd = open(path, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
  if (fd < 0) return -1;
  struct stat st;
  if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_uid == geteuid() &&
      !(st.st_mode & 0022) && private_acl_ok(path, 0)) {
    int n;
    do { n = flock(fd, LOCK_EX); } while (n < 0 && errno == EINTR);
    if (!n) return fd;
  }
  close(fd);
  return -1;
}

int zml_enroll_replace(const char *from, const char *to, const char *dir)
{
  int file = open(from, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
  if (file < 0) return 0;
  int synced = fsync(file) == 0;
  close(file);
  if (!synced || rename(from, to) != 0) return 0;
  return sync_dir(dir);
}

int zml_enroll_write(const char *path, const char *data, size_t size)
{
  int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
  if (fd < 0) return 0;
  size_t written = 0;
  while (written < size) {
    ssize_t n = write(fd, data + written, size - written);
    if (n < 0 && errno == EINTR) continue;
    if (n <= 0) break;
    written += (size_t)n;
  }
  int ok = written == size;
  if (close(fd) != 0) ok = 0;
  if (!ok) unlink(path);
  return ok;
}
#else
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <aclapi.h>
#include <io.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "../launch/windows_spawn.h"
#pragma comment(lib, "advapi32.lib")

/* Create private objects with the current user's SID even under a shared
   inherited ACL. Child files such as the ssh-keygen output inherit this ACL. */
static BOOL private_acl(SECURITY_DESCRIPTOR *sd, PACL *acl)
{
  HANDLE token;
  if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return FALSE;
  DWORD length = 0;
  GetTokenInformation(token, TokenUser, NULL, 0, &length);
  TOKEN_USER *user = malloc(length);
  BOOL ok = user && GetTokenInformation(token, TokenUser, user, length, &length);
  CloseHandle(token);
  if (ok) {
    EXPLICIT_ACCESSW access = {0};
    access.grfAccessPermissions = FILE_ALL_ACCESS;
    access.grfAccessMode = SET_ACCESS;
    access.grfInheritance = SUB_CONTAINERS_AND_OBJECTS_INHERIT;
    access.Trustee.TrusteeForm = TRUSTEE_IS_SID;
    access.Trustee.ptstrName = (LPWSTR)user->User.Sid;
    ok = SetEntriesInAclW(1, &access, NULL, acl) == ERROR_SUCCESS &&
      InitializeSecurityDescriptor(sd, SECURITY_DESCRIPTOR_REVISION) &&
      SetSecurityDescriptorDacl(sd, TRUE, *acl, FALSE) &&
      SetSecurityDescriptorControl(sd, SE_DACL_PROTECTED, SE_DACL_PROTECTED);
  }
  free(user);
  return ok;
}

static BOOL trusted_sid(PSID sid, PSID user)
{
  return EqualSid(sid, user) || IsWellKnownSid(sid, WinLocalSystemSid) ||
    IsWellKnownSid(sid, WinBuiltinAdministratorsSid);
}

static BOOL trusted_object(HANDLE h, int secret)
{
  PSECURITY_DESCRIPTOR descriptor = NULL;
  PSID owner = NULL;
  PACL acl = NULL;
  if (GetSecurityInfo(h, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION |
      DACL_SECURITY_INFORMATION, &owner, NULL, &acl, NULL, &descriptor) != ERROR_SUCCESS)
    return FALSE;
  HANDLE token;
  BOOL ok = FALSE;
  if (acl && OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) {
    DWORD bytes = 0;
    GetTokenInformation(token, TokenUser, NULL, 0, &bytes);
    TOKEN_USER *user = malloc(bytes);
    if (user && GetTokenInformation(token, TokenUser, user, bytes, &bytes)) {
      ok = trusted_sid(owner, user->User.Sid);
      for (DWORD i = 0; ok && i < acl->AceCount; i++) {
        ACE_HEADER *header;
        if (!GetAce(acl, i, (void **)&header)) { ok = FALSE; break; }
        if (header->AceFlags & INHERIT_ONLY_ACE) continue;
        if (header->AceType == ACCESS_DENIED_ACE_TYPE) continue;
        if (header->AceType != ACCESS_ALLOWED_ACE_TYPE) { ok = FALSE; break; }
        ACCESS_ALLOWED_ACE *ace = (ACCESS_ALLOWED_ACE *)header;
        DWORD writes = FILE_WRITE_DATA | FILE_APPEND_DATA | FILE_WRITE_EA |
          FILE_WRITE_ATTRIBUTES | FILE_DELETE_CHILD | DELETE | WRITE_DAC |
          WRITE_OWNER | GENERIC_WRITE | GENERIC_ALL;
        if (secret) writes |= FILE_READ_DATA | GENERIC_READ;
        if ((ace->Mask & writes) && !trusted_sid(&ace->SidStart, user->User.Sid) &&
            !IsWellKnownSid(&ace->SidStart, WinCreatorOwnerRightsSid))
          ok = FALSE;
      }
    }
    free(user);
    CloseHandle(token);
  }
  LocalFree(descriptor);
  return ok;
}

int zml_enroll_stat(const char *path, int secret)
{
  wchar_t *wide = zml_windows_wide(path);
  if (!wide) return -1;
  HANDLE h = CreateFileW(wide, FILE_READ_ATTRIBUTES | READ_CONTROL,
    FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
    FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, NULL);
  DWORD err = GetLastError();
  free(wide);
  if (h == INVALID_HANDLE_VALUE)
    return (err == ERROR_FILE_NOT_FOUND || err == ERROR_PATH_NOT_FOUND) ? 0 : -1;
  BY_HANDLE_FILE_INFORMATION info;
  int result = -1;
  if (GetFileInformationByHandle(h, &info) && trusted_object(h, secret) &&
      !(info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)))
    result = (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ? 2 : 1;
  CloseHandle(h);
  return result;
}

static BOOL directory_id(const char *path, FILE_ID_INFO *id)
{
  wchar_t *wide = zml_windows_wide(path);
  if (!wide) return FALSE;
  HANDLE dir = CreateFileW(wide, FILE_READ_ATTRIBUTES,
    FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
    FILE_FLAG_BACKUP_SEMANTICS, NULL);
  free(wide);
  if (dir == INVALID_HANDLE_VALUE) return FALSE;
  BOOL ok = GetFileInformationByHandleEx(dir, FileIdInfo, id, sizeof *id);
  CloseHandle(dir);
  return ok;
}

int zml_enroll_same_directory(const char *left, const char *right)
{
  FILE_ID_INFO a, b;
  return directory_id(left, &a) && directory_id(right, &b) &&
    a.VolumeSerialNumber == b.VolumeSerialNumber &&
    !memcmp(&a.FileId, &b.FileId, sizeof a.FileId);
}

static int create_dir(const char *path, BOOL allow_existing)
{
  wchar_t *wide = zml_windows_wide(path);
  PACL acl = NULL;
  SECURITY_DESCRIPTOR sd;
  SECURITY_ATTRIBUTES sa = {sizeof(sa), &sd, FALSE};
  BOOL ok = wide && private_acl(&sd, &acl) && (CreateDirectoryW(wide, &sa) ||
    (allow_existing && GetLastError() == ERROR_ALREADY_EXISTS && zml_enroll_stat(path, 0) == 2));
  LocalFree(acl);
  free(wide);
  return ok != FALSE;
}

int zml_enroll_dir(const char *path, const char *parent)
{
  (void)parent;
  return create_dir(path, TRUE);
}

int zml_enroll_new_dir(const char *path)
{
  return create_dir(path, FALSE);
}

void zml_enroll_remove_dir(const char *path)
{
  wchar_t *wide = zml_windows_wide(path);
  if (wide) RemoveDirectoryW(wide);
  free(wide);
}

static HANDLE private_file(const char *path, DWORD access, DWORD share, DWORD create)
{
  wchar_t *wide = zml_windows_wide(path);
  PACL acl = NULL;
  SECURITY_DESCRIPTOR sd;
  SECURITY_ATTRIBUTES sa = {sizeof(sa), &sd, FALSE};
  HANDLE h = INVALID_HANDLE_VALUE;
  if (wide && private_acl(&sd, &acl))
    h = CreateFileW(wide, access, share, &sa, create,
                    FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
  LocalFree(acl);
  free(wide);
  return h;
}

int zml_enroll_lock(const char *path)
{
  HANDLE h = private_file(path, GENERIC_READ | GENERIC_WRITE,
                          FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_ALWAYS);
  if (h == INVALID_HANDLE_VALUE) return -1;
  OVERLAPPED lock = {0};
  BY_HANDLE_FILE_INFORMATION info;
  if (GetFileInformationByHandle(h, &info) && trusted_object(h, 0) &&
      !(info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) &&
      LockFileEx(h, LOCKFILE_EXCLUSIVE_LOCK, 0, 1, 0, &lock)) {
    int fd = _open_osfhandle((intptr_t)h, _O_RDWR | _O_NOINHERIT);
    if (fd >= 0) return fd;
  }
  CloseHandle(h);
  return -1;
}

int zml_enroll_replace(const char *from, const char *to, const char *dir)
{
  (void)dir;
  wchar_t *a = zml_windows_wide(from), *b = zml_windows_wide(to);
  BOOL ok = a && b && MoveFileExW(a, b, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
  free(a);
  free(b);
  return ok != FALSE;
}

int zml_enroll_write(const char *path, const char *data, size_t size)
{
  HANDLE h = private_file(path, GENERIC_WRITE, 0, CREATE_NEW);
  if (h == INVALID_HANDLE_VALUE) return 0;
  DWORD written = 0;
  BOOL ok = size <= MAXDWORD && WriteFile(h, data, (DWORD)size, &written, NULL) &&
    written == size && FlushFileBuffers(h);
  CloseHandle(h);
  if (!ok) {
    wchar_t *wide = zml_windows_wide(path);
    if (wide) DeleteFileW(wide);
    free(wide);
  }
  return ok != FALSE;
}
#endif

#include <stdio.h>

size_t zml_enroll_input(unsigned char *data, size_t capacity)
{
#ifdef _WIN32
  int fd = _fileno(stdin);
  if (fd < 0 || _isatty(fd) || _setmode(fd, _O_BINARY) == -1) return 0;
#else
  if (isatty(fileno(stdin))) return 0;
#endif
  size_t count = fread(data, 1, capacity, stdin);
  return !ferror(stdin) && count < capacity ? count : 0;
}
