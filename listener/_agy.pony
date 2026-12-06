use "backpressure"
use "collections"
use "files"
use "process"

use @zml_agy_lock[I32](path: Pointer[U8] tag)
use @zml_agy_signals[None]()
use @close[I32](fd: I32) if posix
use @zml_guard_spawn[I32](path: Pointer[U8] tag,
  argv: Pointer[Pointer[U8] tag] tag, output: Pointer[I32]) if posix
use @zml_child_status[I32](pid: I32) if posix
use @read[ISize](fd: I32, buf: Pointer[U8] tag, size: USize) if posix
use @pony_os_errno[I32]()
use @getpid[I32]() if posix
use @GetCurrentProcessId[U32]() if windows
use @GetConsoleMode[I32](handle: USize, mode: Pointer[U32]) if windows
use @GetStdHandle[USize](which: U32) if windows
use @umask[U32](mode: U32) if posix
use @access[I32](path: Pointer[U8] tag, mode: I32) if posix

primitive _AgyCommand
  fun tag start(env: Env) =>
    @zml_agy_signals()
    let usage: String =
      ifdef windows then "usage: zulip-agy [-h] name"
      else "Usage: zulip-agy \"Bot display name\"" end +
      "\nStart this daemon with the Antigravity CLI run_command tool."
    try
      let count = env.args(2)?.usize()?
      let literal =
        ifdef windows then
          (count == 2) and (_LauncherArg(env, 1)? == "--")
        else false end
      let name =
        if count == 0 then ""
        else _LauncherArg(env, if literal then 2 else 1 end)? end
      if (count == 1) and ((name == "-h") or (name == "--help")) then
        _Output.notice(usage)
        return
      end
      if ((count != 1) and not literal) or (name.size() == 0) then error end
      let cid =
        try _conversation(_var(env, "ANTIGRAVITY_CONVERSATION_ID"))?
        else "" end
      if (cid == "") or (_var(env, "ANTIGRAVITY_LS_ADDRESS") == "") or
        (_var(env, "ANTIGRAVITY_CSRF_TOKEN") == "")
      then
        _Output.status("Start zulip-agy inside Antigravity with run_command.")
        env.exitcode(ifdef windows then 2 else 1 end)
        return
      end
      let home: String =
        ifdef windows then
          let user = _var(env, "USERPROFILE")
          let homepath = _var(env, "HOMEPATH")
          if user.size() > 0 then user
          elseif qualified(homepath) or homepath.at(":", 1) then homepath
          elseif homepath.size() > 0 then _var(env, "HOMEDRIVE") + homepath
          else "" end
        else _var(env, "HOME") end
      if home == "" then
        _Output.status("Cannot locate the conversation owner's home directory.")
        env.exitcode(1)
        return
      end
      let dir = Path.join(home, ".cache/zulip-mention-listener")
      ifdef posix then @umask(0x3f) end
      if not FilePath(FileAuth(env.root), dir).mkdir() then
        _Output.status("Cannot open the conversation lock directory.")
        env.exitcode(1)
        return
      end
      let lock = Path.join(dir, "agy-" + cid.lower() + ".lock")
      match @zml_agy_lock(lock.cstring())
      | 1 => None
      | 0 =>
        _Output.status("A listener already owns this Antigravity conversation.")
        env.exitcode(ifdef windows then 2 else 1 end)
        return
      else
        _Output.status("Cannot lock the Antigravity conversation.")
        env.exitcode(1)
        return
      end
      let api = ifdef windows then "agy.exe" else "agentapi" end
      let helper = ifdef windows then "python.exe" else "zulip-enroll" end
      try
        let executable = _find(env, api)?
        let enroll = _find(env, helper)?
        _Agy(env, cid, executable, enroll, home, name)
      else
        _Output.status(
          "zulip-agy requires " + api + " and " + helper + " on PATH.")
        env.exitcode(ifdef windows then 2 else 1 end)
      end
    else
      _Output.status(usage)
      env.exitcode(2)
    end

  fun qualified(s: String): Bool =>
    try
      let c = s(0)?
      if (s(1)? == ':') and Path.is_sep(s(2)?) then
        return ((c >= 'A') and (c <= 'Z')) or ((c >= 'a') and (c <= 'z'))
      end
      if Path.is_sep(c) and Path.is_sep(s(1)?) then
        let unc = s.trim(2).split("/\\")
        return (unc(0)?.size() > 0) and (unc(1)?.size() > 0)
      end
    end
    false

  fun tag _conversation(raw: String): String ? =>
    ifdef windows then
      let s = raw.clone()
      s.replace("urn:", "")
      s.replace("uuid:", "")
      s.strip("{}")
      s.replace("-", "")
      if s.size() != 32 then error end
      let uuid = recover iso String(36) end
      let digits: String = consume s
      for (i, c) in digits.array().pairs() do
        _HexDigit(c)?
        match i
        | 8 | 12 | 16 | 20 => uuid.push('-')
        end
        uuid.push(c)
      end
      uuid.lower_in_place()
      consume uuid
    else
      if not _ThreadUUID(raw) then error end
      raw
    end

  fun tag _var(env: Env, name: String): String =>
    ifdef windows then
      let prefix: String = name.lower() + "="
      for entry in env.vars.values() do
        if entry.lower().at(prefix) then return entry.trim(prefix.size()) end
      end
      ""
    else Listener._var(env, name) end

  fun tag _find(env: Env, name: String): String ? =>
    for raw in _var(env, "PATH").split(Path.list_sep()).values() do
      let dir: String =
        ifdef windows then recover val raw.clone() .> strip("\"") end
        else raw end
      ifdef windows then if not qualified(dir) then continue end end
      let path = FilePath(FileAuth(env.root), Path.join(dir, name))
      try
        if FileInfo(path)?.file then
          ifdef posix then
            if @access(path.path.cstring(), 1) != 0 then continue end
          end
          return path.path
        end
      end
    end
    error

actor _Agy
  let _env: Env
  let _cid: String
  let _api: String

  new create(
    env: Env,
    cid: String,
    api: String,
    helper: String,
    home: String,
    name: String)
  =>
    _env = env
    _cid = cid
    _api = api
    let args = recover iso Array[String] end
    ifdef windows then
      args.push(Path.join(home, ".agents/skills/zulip/zulip-enroll.py"))
    end
    args.push("--session")
    args.push("antigravity:" + cid)
    args.push("--")
    args.push(name)
    if not _run(helper, consume args, None) then enrolled(1, "") end

  be enrolled(status: I32, path: String) =>
    if (status != 0) or (path == "") then
      _Output.status("Could not enroll this Antigravity conversation.")
      _env.exitcode(
        ifdef windows then 1 else if status == 0 then 1 else status end end)
      return
    end
    ifdef windows then _Output.status("Zulip profile: " + path) end
    _Session(_env, path, false where agy = this)

  be send_notice(session: _Session, notice: String) =>
    let args = recover iso Array[String] end
    ifdef windows then args.push("agentapi") end
    args.push("send-message")
    args.push(_cid)
    args.push(notice)
    if not _run(_api, consume args, session) then
      session.delivery_complete(false)
    end

  fun _run(
    program: String,
    args: Array[String] val,
    session: (_Session | None))
    : Bool
  =>
    try
      let exe = _env.args(0)?
      let owner =
        ifdef windows then @GetCurrentProcessId().string()
        elseif posix then @getpid().string() else "" end
      let input: ISize =
        ifdef windows then
          let h = @GetStdHandle(U32(-10))
          var mode: U32 = 0
          if @GetConsoleMode(h, addressof mode) != 0 then -2 else h.isize() end
        else -1 end
      let argv = recover iso Array[String] end
      argv.push(ifdef windows then "zulip-mention-listener.exe" else exe end)
      argv.push("--agy-child")
      argv.push(owner)
      argv.push(input.string())
      argv.push(if session is None then "enroll" else "send" end)
      argv.push("arg=" + program)
      for a in args.values() do argv.push("arg=" + a) end
      ifdef posix then
        let strings: Array[String] val = consume argv
        let raw = _AgyArgv(strings)
        var fd: I32 = -1
        let pid = @zml_guard_spawn(exe.cstring(), raw.cpointer(), addressof fd)
        if pid < 0 then
          if session is None then
            _Output.status("Cannot start enrollment (errno " +
              @pony_os_errno().string() + ").")
          end
          return false
        end
        let out = String
        let buf = Array[U8].init(0, 4096)
        var ok = true
        repeat
          let n = @read(fd, buf.cpointer(), buf.size())
          if n == 0 then break end
          if n < 0 then
            if @pony_os_errno() == 4 then continue end
            ok = false
            break
          end
          if (out.size() + n.usize()) > 131072 then ok = false end
          if ok then out.append(buf, 0, n.usize()) end
        until false end
        @close(fd)
        let status = @zml_child_status(pid)
        match session
        | let s: _Session => s.delivery_complete(ok and (status == 0))
        else
          out.rstrip("\n")
          enrolled(if ok then status else 1 end, out.clone())
        end
        true
      elseif windows then
        for i in Range[USize].till(0, argv.size()) do
          argv(i)? = _WinArg(argv(i)?)
        end
        let child =
          StartProcess(
            StartProcessAuth(_env.root),
            ApplyReleaseBackpressureAuth(_env.root),
            _AgyResult(this, session, _env.err),
            FilePath(FileAuth(_env.root), exe),
            consume argv,
            _env.vars)
        match \exhaustive\ child
        | let p: ProcessMonitor => p.done_writing(); true
        | let failure: ProcessError =>
          if session is None then _Output.status(failure.string()) end
          false
        end
      else false end
    else false end

class _AgyResult is ProcessNotify
  let _daemon: _Agy
  let _session: (_Session | None)
  let _err: OutStream
  embed _path: String ref = String
  var _overflow: Bool = false
  var _finished: Bool = false

  new iso create(daemon: _Agy, session: (_Session | None), err: OutStream) =>
    _daemon = daemon
    _session = session
    _err = err

  fun ref stdout(p: ProcessMonitor ref, data: Array[U8] iso) =>
    if (_session is None) and not _overflow then
      if (_path.size() + data.size()) > 131072 then _overflow = true
      else _path.append(consume data) end
    end

  fun ref stderr(p: ProcessMonitor ref, data: Array[U8] iso) =>
    if _session is None then _err.write(consume data) end

  fun ref failed(p: ProcessMonitor ref, err: ProcessError) => _done(1)

  fun ref dispose(p: ProcessMonitor ref, status: ProcessExitStatus) =>
    match status
    | let e: Exited => _done(e.exit_code())
    else _done(1) end

  fun ref _done(status: I32) =>
    if _finished then return end
    _finished = true
    match _session
    | let s: _Session => s.delivery_complete(status == 0)
    else
      ifdef windows then _path.strip() else _path.rstrip("\n") end
      _daemon.enrolled(if _overflow then 1 else status end, _path.clone())
    end

primitive _WinArg
  fun line(args: ReadSeq[String] box): String =>
    let out = recover iso String end
    for arg in args.values() do
      if out.size() > 0 then out.push(' ') end
      out.append(apply(arg))
    end
    consume out

  fun apply(s: String): String =>
    let out = recover iso String(s.size() + 2) end
    out.push('"')
    var slashes: USize = 0
    for c in s.values() do
      if c == '\\' then slashes = slashes + 1; continue end
      if c == '"' then slashes = (slashes * 2) + 1 end
      out.append("\\".repeat_str(slashes))
      slashes = 0
      out.push(c)
    end
    out.append("\\".repeat_str(slashes * 2))
    out.push('"')
    consume out
