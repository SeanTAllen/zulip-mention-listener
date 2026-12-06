use "collections"
use "files"
use "time"

use @Sleep[None](ms: U32) if windows
use @usleep[I32](us: U32) if posix
use @zml_launch_pipe[I32](exe: Pointer[U8] tag,
  args: Pointer[Pointer[U8] tag] tag, child: Pointer[I32]) if posix
use @zml_launch_read[ISize](fd: I32, data: Pointer[U8] tag, size: USize)
use @zml_launch_exec[I32](exe: Pointer[U8] tag,
  args: Pointer[Pointer[U8] tag] tag, ignore_pipe: I32) if posix
use @zml_guard_signals[I32]() if posix
use @zml_group_term[None](pid: I32) if posix
use @getppid[I32]() if posix
use @setsid[I32]() if posix
use @mkdtemp[Pointer[U8]](path: Pointer[U8] tag) if posix
use @unlink[I32](path: Pointer[U8] tag) if posix
use @rmdir[I32](path: Pointer[U8] tag) if posix

primitive _LauncherArg
  fun apply(env: Env, index: USize): String ? =>
    ifdef windows then
      _AgyCommand._var(env, "ZML_LAUNCH_ARG_" + index.string())
    else
      let arg = env.args(3 + index)?
      if not arg.at("arg=") then error end
      arg.trim(4)
    end

primitive _CodexLauncher
  fun apply(env: Env) =>
    let usage: String =
      ifdef windows then "usage: " else "Usage: " end +
      "zulip-codex [resume THREAD_UUID]"
    try
      let count = env.args(2)?.usize()?
      let first = if count > 0 then _LauncherArg(env, 1)? else "" end
      var resume_id: String = ""
      if (count == 1) and _help(first) then
        _Output.notice(usage + "\nStart an interactive Codex session " +
          "with Zulip notices, or resume a saved thread.")
        return
      elseif count > 0 then
        if (first != "resume") or (count < 2) then error end
        var raw = _LauncherArg(env, 2)?
        ifdef windows then
          if (count == 2) and _help(raw) then
            _Output.notice("usage: zulip-codex resume THREAD_UUID")
            return
          end
          if (count == 3) and (raw == "--") then raw = _LauncherArg(env, 3)?
          elseif count != 2 then error end
        else
          if count != 2 then error end
        end
        resume_id = _AgyCommand._conversation(raw)?.lower()
      end
      try
        let program = ifdef windows then "codex.exe" else "codex" end
        let codex =
          try _AgyCommand._find(env, program)?
          else
            _Output.status("zulip-codex requires " + program + " on PATH.")
            env.exitcode(ifdef windows then 2 else 1 end)
            return
          end
        _start(env, codex, resume_id)?
      else
        _Output.status("zulip-codex could not start the session.")
        env.exitcode(1)
      end
    else
      _Output.status(usage)
      env.exitcode(2)
    end

  fun _help(arg: String): Bool => (arg == "-h") or (arg == "--help")

  fun _start(env: Env, codex: String, thread: String) ? =>
    let exe = env.args(0)?
    let endpoint =
      ifdef windows then _WindowsCodex.start(env, codex, thread)?
      elseif posix then
        let args: Array[String] val =
          [exe; "--codex-guard"; @getpid().string(); "arg=" + codex; thread]
        let argv = _AgyArgv(args)
        let fd = @zml_launch_pipe(exe.cstring(), argv.cpointer(), Pointer[I32])
        if fd < 0 then error end
        let url = _line(fd, 30_000_000_000)
        @close(fd)
        url
      else error end
    if endpoint == "" then error end
    let tui = Array[String]
    tui.push(codex)
    tui.push("--remote")
    tui.push(endpoint)
    ifdef windows then
      tui.push("--remote-auth-token-env")
      tui.push("ZULIP_CODEX_LOCAL_TOKEN")
    end
    if thread != "" then tui.push("resume"); tui.push(thread) end
    ifdef windows then
      let line = _WinArg.line(tui)
      env.exitcode(@zml_launch_console(codex.cstring(), line.cstring()))
    elseif posix then
      let argv = _AgyArgv(tui)
      let ignore_pipe: I32 = if env.args(3)? == "ignore" then 1 else 0 end
      @zml_launch_exec(codex.cstring(), argv.cpointer(), ignore_pipe)
      error
    end

  fun _line(fd: I32, timeout: U64): String =>
    let deadline = Time.nanos() + timeout
    let data = Array[U8] .> undefined(256)
    let line = recover iso String end
    while (Time.nanos() < deadline) and (line.size() < 256) do
      let count = @zml_launch_read(fd, data.cpointer(), data.size())
      if count < 0 then return "" end
      for i in Range[USize].till(0, count.usize()) do
        try
          let byte = data(i)?
          if byte == '\n' then
            ifdef windows then line.rstrip("\r") end
            return consume line
          end
          line.push(byte)
        end
      end
      if count == 0 then _LaunchPause() end
    end
    ""

primitive _LaunchPause
  fun apply() =>
    ifdef windows then @Sleep(10)
    elseif posix then @usleep(10_000) end

primitive _CodexGuard
  fun apply(env: Env) =>
    ifdef posix then
      try
        let owner = env.args(2)?.i32()?
        if (@setsid() < 0) or (@getppid() != owner) or
          (@zml_guard_signals() != 0)
        then error end
        let name = "/tmp/zulip-codex.XXXXXXXX".clone()
        if @mkdtemp(name.cstring()).is_null() then error end
        let socket: String = name + "/server.sock"
        let exe = env.args(0)?
        let url: String = "unix://" + socket
        let args: Array[String] val =
          [exe; "--codex-server"; url; env.args(3)?; env.args(4)?]
        let argv = _AgyArgv(args)
        let pid = @zml_group_spawn(exe.cstring(), argv.cpointer(), 0)
        @close(1)
        @close(2)
        if pid > 0 then
          @zml_wait_owner_or_child(owner, pid, -1)
          @zml_group_term(pid)
          let deadline = Time.nanos() + 2_000_000_000
          var now = Time.nanos()
          while now < deadline do
            @usleep(((deadline - now) / 1000).min(999_999).u32())
            now = Time.nanos()
          end
          @zml_group_reap(pid)
        end
        @unlink(socket.cstring())
        @rmdir(name.cstring())
      else env.exitcode(1) end
    else env.exitcode(1) end
