use "time"

use @zml_server_spawn[I32](exe: Pointer[U8] tag,
  args: Pointer[Pointer[U8] tag] tag) if posix
use @zml_is_socket[I32](path: Pointer[U8] tag) if posix
use @zml_server_exited[I32](pid: I32) if posix

use @zml_wait_server[None](server: I32, observer: I32) if posix

primitive _CodexServer
  fun apply(env: Env) =>
    ifdef posix then
      try
        let url = env.args(2)?
        let socket = url.trim(7)
        let codex = env.args(3)?.trim(4)
        let args: Array[String] val = [codex; "app-server"; "--listen"; url]
        let argv = _AgyArgv(args)
        let server = @zml_server_spawn(codex.cstring(), argv.cpointer())
        if server < 0 then error end
        let deadline = Time.nanos() + 10_000_000_000
        while @zml_is_socket(socket.cstring()) == 0 do
          if (Time.nanos() >= deadline) or (@zml_server_exited(server) != 0)
          then error end
          _LaunchPause()
        end
        let exe = env.args(0)?
        let observer: Array[String] val =
          [exe; "--codex-worker"; url; env.args(4)?]
        let raw = _AgyArgv(observer)
        var pid: I32 = -1
        let fd = @zml_launch_pipe(exe.cstring(), raw.cpointer(), addressof pid)
        if fd < 0 then error end
        let ready = _CodexLauncher._line(fd, 12_000_000_000)
        @close(fd)
        if ready != "ready" then error end
        _Output.notice(url)
        @close(1)
        @zml_wait_server(server, pid)
      else
        _Output.status("The Codex server or its observer did not start.")
        env.exitcode(1)
      end
    else env.exitcode(1) end
