use "backpressure"
use "files"
use "process"
use "collections"

use @zml_enroll_spawn[I32](path: Pointer[U8] tag,
  argv: Pointer[Pointer[U8] tag] tag, interactive: I32) if posix
use @zml_enroll_reap[I32](pid: I32) if posix

interface tag _EnrollClient
  be result(output: (String | None))

class _EnrollOutput is ProcessNotify
  let _client: _EnrollClient
  let _diagnostics: (OutStream | None)
  let _err: OutStream
  let _tool: String
  embed _data: String ref = String
  var _ok: Bool = true
  var _done: Bool = false

  new iso create(
    client: _EnrollClient,
    diagnostics: (OutStream | None),
    err: OutStream,
    tool: String)
  =>
    _client = client
    _diagnostics = diagnostics
    _err = err
    _tool = tool

  fun ref stdout(p: ProcessMonitor ref, data: Array[U8] iso) =>
    if _ok then
      if (_data.size() + data.size()) > 65_536 then
        _ok = false
        p.dispose()
      else _data.append(consume data) end
    end

  fun ref stderr(p: ProcessMonitor ref, data: Array[U8] iso) =>
    match _diagnostics
    | let out: OutStream => out.write(consume data)
    end

  fun ref failed(p: ProcessMonitor ref, err: ProcessError) =>
    _ok = false
    p.dispose()
    if err.error_type is WaitpidError then _finish(false) end

  fun ref dispose(p: ProcessMonitor ref, status: ProcessExitStatus) =>
    match status
    | let e: Exited =>
      if e.exit_code() == 124 then _err.print(_tool + " timed out.") end
      _finish(e.exit_code() == 0)
    else _finish(false) end

  fun ref _finish(success: Bool) =>
    if _done then return end
    _done = true
    _client.result(if _ok and success then _data.clone() else None end)

primitive _EnrollProcess
  fun apply(
    env: Env,
    client: _EnrollClient,
    tool: String,
    args: Array[String] val,
    input: String = "",
    bootstrap: Bool = false,
    cwd: (String | None) = None) ?
  =>
    let name = ifdef windows then tool + ".exe" else tool end
    let exe =
      try _locate(env, name)?
      else
        env.err.print("Cannot find " + name + ". Install OpenSSH on PATH.")
        error
      end
    let listener = env.args(0)?
    let owner =
      ifdef windows then @GetCurrentProcessId().string()
      elseif posix then @getpid().string() else error end
    let guard = Array[String]
    guard.push(listener)
    guard.push("--enroll-child")
    guard.push(owner)
    guard.push(if bootstrap then "120000" else "60000" end)
    guard.push(if bootstrap then "interactive" else "batch" end)
    guard.push("arg=" + exe)
    for i in Range[USize].till(1, args.size()) do
      guard.push("arg=" + args(i)?)
    end
    let argv = recover iso Array[String] end
    for arg in guard.values() do
      ifdef windows then argv.push(_WinArg(arg)) else argv.push(arg) end
    end
    let diagnostics = if bootstrap then env.err end
    let check = _EnrollOutput(client, diagnostics, env.err, tool)
    let working: (FilePath | None) =
      match cwd
      | let path: String => FilePath(FileAuth(env.root), path)
      end
    match StartProcess(
      StartProcessAuth(env.root),
      ApplyReleaseBackpressureAuth(env.root),
      consume check,
      FilePath(FileAuth(env.root), listener),
      consume argv,
      env.vars,
      working)
    | let child: ProcessMonitor =>
      if input.size() > 0 then child.write(input) end
      child.done_writing()
    else error end

  fun _locate(env: Env, name: String): String ? =>
    try _AgyCommand._find(env, name)?
    else
      ifdef windows then
        let dir = _AgyCommand._var(env, "ProgramFiles")
        if not _AgyCommand.qualified(dir) then error end
        let path = Path.join(dir, "Git/usr/bin/" + name)
        if not FileInfo(FilePath(FileAuth(env.root), path))?.file then error end
        path
      else error end
    end

primitive _EnrollGuard
  fun apply(env: Env) =>
    try
      let owner = env.args(2)?.u32()?
      let timeout = env.args(3)?.u32()?
      let interactive: I32 = if env.args(4)? == "interactive" then 1 else 0 end
      let argv = Array[String]
      for i in Range[USize].till(5, env.args.size()) do
        let a = env.args(i)?
        if not a.at("arg=") then error end
        argv.push(a.trim(4))
      end
      let exe = argv(0)?
      ifdef windows then
        let cmd = _WinArg.line(argv)
        let input = USize.max_value() - 2
        env.exitcode(
          @zml_win_run(exe.cstring(), cmd.cstring(), owner, input, timeout))
      elseif posix then
        if ((interactive == 0) and (@setsid() < 0)) or
          (@getppid() != owner.i32()) or (@zml_guard_signals() != 0)
        then
          error
        end
        let args = _AgyArgv(argv)
        let pid = @zml_enroll_spawn(exe.cstring(), args.cpointer(), interactive)
        if pid < 0 then error end
        let status = @zml_wait_owner_or_child(owner.i32(), pid, timeout.i32())
        let result = @zml_enroll_reap(pid)
        env.exitcode(
          if status == 0 then 124
          elseif (status == 1) and (result == 0) then 0
          else 1 end)
      end
    else env.exitcode(1) end
