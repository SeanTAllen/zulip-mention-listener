use "crypto"
use "files"

use @zml_binding_open[I32](path: Pointer[U8] tag)
use @zml_binding_lock[I32](fd: I32)
use @zml_binding_unlock[None](fd: I32)
use @pread[ISize](fd: I32, data: Pointer[U8] tag, size: USize, offset: I64)
  if not windows
use @pwrite[ISize](fd: I32, data: Pointer[U8] tag, size: USize, offset: I64)
  if not windows
use @_write[I32](fd: I32, data: Pointer[U8] tag, size: U32) if windows
use @pony_os_lseek[I64](fd: I32, offset: I64, base: I32) if windows
use @pony_os_ftruncate[I32](fd: I32, length: I64)
use @memcmp[I32](left: Pointer[U8] tag, right: Pointer[U8] tag, size: USize)
use @zml_pipe_try_write[I32](data: Pointer[U8] tag, size: U32)
use @zml_process_birth[I32](pid: U32, stamp: Pointer[U64]) if not linux
use @strtoul[ULong](s: Pointer[U8] tag, stop: Pointer[Pointer[U8]], base: I32)
use @strtoull[U64](s: USize, stop: Pointer[Pointer[U8]], base: I32)
use @exit[None](status: I32)

primitive _BindingBuffer
  fun apply(): Array[U8] iso^ =>
    // One byte beyond the longest valid record detects a trailing byte.
    recover iso Array[U8] .> undefined(98) end

primitive _ProcessGone

primitive _BindingOwner
  fun birth(pid: U32): (U64 | _ProcessGone | None) =>
    ifdef linux then
      let path = "/proc/" + pid.string() + "/stat"
      let f = @fopen(path.cstring(), "rb".cstring())
      if f.is_null() then
        if @pony_os_errno() == 2 then return _ProcessGone end
        return None
      end
      let buf = recover iso Array[U8] .> undefined(4096) end
      let size = @fread(buf.cpointer(), 1, buf.size(), f)
      let ok = (@ferror(f) == 0) and (size < buf.size())
      @fclose(f)
      if ok then
        buf.truncate(size)
        let stat = String.from_array(consume buf)
        try
          let fields = stat.trim((stat.rfind(")")? + 2).usize()).split(" ")
          let stamp = fields(19)?.u64(10)?
          if stamp > 0 then return stamp end
        end
      end
    else
      var stamp: U64 = 0
      match @zml_process_birth(pid, addressof stamp)
      | 1 => return stamp
      | 0 => return _ProcessGone
      end
    end
    None

  fun stale(name: String): Bool =>
    let data = name.cstring()
    var dash = Pointer[U8]
    let pid = @strtoul(data, addressof dash, 10)
    if (pid == 0) or (pid > 0x7fffffff) then return false end
    let offset = dash.usize() - data.usize()
    if not name.at("-", offset.isize()) then return false end
    var stop = Pointer[U8]
    let stamp = @strtoull(data.usize() + offset + 1, addressof stop, 10)
    if (stamp == 0) or ((stop.usize() - data.usize()) != name.size()) then
      return false
    end
    match birth(pid.u32())
    | let live: U64 => live != stamp
    | _ProcessGone => true
    else false end

class _BindingLock
  let _fd: I32

  new create(fd: I32) ? =>
    _fd = fd
    if @zml_binding_lock(fd) == 0 then error end

  fun dispose() => @zml_binding_unlock(_fd)

primitive _BindingPaused

primitive _BindingStart
primitive _BindingEnd
primitive _BindingPrompt

type _BindingAction is (_BindingStart | _BindingEnd | _BindingPrompt)

class val _BindingFile
  let _fd: I32

  new val create(dir: String, owner: String) ? =>
    _fd =
      try
        for c in owner.values() do
          if (c < '0') or (c > '9') then error end
        end
        let pid = owner.u32(10)?
        if (pid == 0) or (pid > 0x7fffffff) then error end
        let stamp = _BindingOwner.birth(pid) as U64
        let path = Path.join(dir, pid.string() + "-" + stamp.string())
        @zml_binding_open(path.cstring())
      else -1 end
    if _fd < 0 then error end

  fun _read(data: Pointer[U8] tag, size: USize): ISize =>
    ifdef windows then
      if @pony_os_lseek(_fd, 0, 0) != 0 then return -1 end
      @_read(_fd, data, size.u32()).isize()
    else @pread(_fd, data, size, 0)
    end

  fun _read_record(): String ? =>
    let buf = _BindingBuffer()
    let n = _read(buf.cpointer(), buf.size())
    if (n < 0) or (n.usize() == buf.size()) then error end
    buf.truncate(n.usize())
    String.from_array(consume buf)

  fun _write_record(record: String) ? =>
    let n = record.size()
    ifdef windows then
      if (@pony_os_lseek(_fd, 0, 0) != 0) or
        (@_write(_fd, record.cstring(), n.u32()) != n.i32())
      then error end
    else
      if @pwrite(_fd, record.cstring(), n, 0) != n.isize() then error end
    end
    if @pony_os_ftruncate(_fd, n.i64()) != 0 then error end

  fun _state(record: String): (String | _BindingPaused | None) ? =>
    if record.size() == 0 then return None end
    if not record.at(" ", 32) or not _EnrollText.hex(record.trim(0, 32), 32)
    then error end
    let digest = record.trim(33)
    if digest == "-" then return _BindingPaused end
    if not _EnrollText.hex(digest, 64) then error end
    digest

  fun update(digest: String, action: _BindingAction): Bool ? =>
    with lock = _BindingLock(_fd)? do
      let state =
        try _state(_read_record()?)?
        else
          if action isnt _BindingStart then error end
          None
        end
      let same =
        match state
        | let active: String => active == digest
        else false end
      match \exhaustive\ action
      | _BindingStart => if same then return false end
      | _BindingEnd => if not same then return false end
      | _BindingPrompt =>
        // A late prompt must leave a newer selection alone.
        if state isnt _BindingPaused then return false end
      end
      let generation = ToHexString(RandBytes(16)?)
      let next = if action is _BindingEnd then "-" else digest end
      _write_record(generation + " " + next)?
      true
    end

  fun val select(controller: _ClaudeBinding): _BindingSelection =>
    try
      with lock = _BindingLock(_fd)? do
        let record = _read_record()?
        let digest =
          match _state(record)?
          | let active: String => active
          else "" end
        _BindingSelection(controller, this, record, digest)
      end
    else _BindingSelection(controller, this, "", "") end

  fun check(record: String, scratch: Array[U8] ref, line: (String | None)):
    I32
  =>
    if @zml_binding_lock(_fd) == 0 then return -2 end
    let n = _read(scratch.cpointer(), scratch.size())
    let result: I32 =
      if (n != record.size().isize()) or
        (@memcmp(scratch.cpointer(), record.cpointer(), record.size()) != 0)
      then -2
      else
        match line
        | let text: String =>
          @zml_pipe_try_write(text.cpointer(), text.size().u32())
        else 1 end
      end
    @zml_binding_unlock(_fd)
    result

  fun _final() =>
    if _fd >= 0 then
      ifdef windows then @_close(_fd) elseif posix then @close(_fd) end
    end

class val _BindingSelection
  let controller: _ClaudeBinding
  let _file: _BindingFile
  let _record: String
  let digest: String

  new val create(
    controller': _ClaudeBinding,
    file: _BindingFile,
    record: String,
    digest': String)
  =>
    controller = controller'
    _file = file
    _record = record
    digest = digest'

  fun changed(scratch: Array[U8] ref): Bool =>
    _file.check(_record, scratch, None) != 1

  fun notice(text: String) =>
    let line: String = text + ifdef windows then "\r\n" else "\n" end
    if line.size() > U32.max_value().usize() then @exit(1) end
    let scratch: Array[U8] = _BindingBuffer()
    repeat
      match _file.check(_record, scratch, line)
      | -2 => return
      | 1 => return
      | 0 =>
        ifdef windows then @Sleep(20) elseif posix then @usleep(20_000) end
      else
        _Output.status("Zulip mention listener stopped. " +
          "Cannot write a complete notice.")
        @exit(1)
        return
      end
    until false end
