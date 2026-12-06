use "collections"
use "files"

use @zml_guard_init[I32](owner: I32) if posix
use @zml_group_spawn[I32](path: Pointer[U8] tag,
  argv: Pointer[Pointer[U8] tag] tag, quiet: I32) if posix
use @zml_wait_owner_or_child[I32](owner: I32, pid: I32, timeout: I32) if posix
use @zml_group_reap[I32](pid: I32) if posix
use @zml_win_run[I32](path: Pointer[U8] tag, command: Pointer[U8] tag,
  owner: U32, input: USize, timeout_ms: U32) if windows
use @SetEnvironmentVariableA[I32](name: Pointer[U8] tag, value: Pointer[U8] tag)
  if windows

primitive _AgyChild
  fun apply(env: Env) =>
    ifdef windows then @zml_agy_signals() end
    try
      let owner = env.args(2)?.u32()?
      let input = env.args(3)?.isize()?
      let send = env.args(4)? == "send"
      let args = Array[String]
      for i in Range[USize].till(5, env.args.size()) do
        let a = env.args(i)?
        if not a.at("arg=") then error end
        args.push(a.trim(4))
      end
      let prog = args(0)?
      ifdef posix then
        if @zml_guard_init(owner.i32()) != 0 then error end
        let argv = _AgyArgv(args)
        let quiet: I32 = if send then 1 else 0 end
        var pid = @zml_group_spawn(prog.cstring(), argv.cpointer(), quiet)
        ifdef linux then
          if (pid < 0) and (@pony_os_errno() == 8) then
            args.unshift("/bin/sh")
            let shell_args = _AgyArgv(args)
            let sh = "/bin/sh"
            pid = @zml_group_spawn(sh.cstring(), shell_args.cpointer(), quiet)
          end
        end
        if pid < 0 then
          if not send then
            _Output.status(
              "Cannot start the enrollment helper (errno " +
              @pony_os_errno().string() + ").")
          end
          error
        end
        let timeout: I32 = if send then 20_000 else -1 end
        let finished = @zml_wait_owner_or_child(owner.i32(), pid, timeout)
        let status = @zml_group_reap(pid)
        @close(3)
        env.exitcode(if finished == 1 then status else 1 end)
      elseif windows then
        if not send then
          let dir = _AgyCommand._var(env, "ProgramFiles")
          let git = Path.join(dir, "Git/usr/bin")
          let has_git =
            try FileInfo(FilePath(FileAuth(env.root), git))?.directory
            else false end
          if _AgyCommand.qualified(dir) and has_git then
            let path: String = git + ";" + _AgyCommand._var(env, "PATH")
            if @SetEnvironmentVariableA("PATH".cstring(), path.cstring()) == 0
            then error end
          end
          if @SetEnvironmentVariableA(
            "PYTHONIOENCODING".cstring(), "utf-8".cstring()) == 0
          then error end
        end
        let line = String
        for arg in args.values() do
          if line.size() > 0 then line.push(' ') end
          line.append(_WinArg(arg))
        end
        let timeout: U32 = if send then 20_000 else U32.max_value() end
        env.exitcode(
          @zml_win_run(
            prog.cstring(), line.cstring(), owner, input.usize(), timeout))
      end
    else env.exitcode(1) end

primitive _AgyArgv
  fun apply(args: ReadSeq[String] box): Array[Pointer[U8] tag] =>
    let argv = Array[Pointer[U8] tag](args.size() + 1)
    for arg in args.values() do argv.push(arg.cstring()) end
    argv.push(Pointer[U8])
    argv
