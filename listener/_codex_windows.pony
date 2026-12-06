use "collections"
use "crypto"

use @SetEnvironmentVariableA[I32](name: Pointer[U8] tag, value: Pointer[U8] tag)
  if windows
use @GetLastError[U32]() if windows
use @SetConsoleMode[I32](handle: USize, mode: U32) if windows

use @zml_launch_hidden[I32](exe: Pointer[U8] tag, line: Pointer[U8] tag,
  merged: I32) if windows
use @zml_launch_console[I32](exe: Pointer[U8] tag, line: Pointer[U8] tag)
  if windows
use @_read[I32](fd: I32, data: Pointer[U8] tag, size: U32) if windows
use @_close[I32](fd: I32) if windows
use @zml_codex_console[I32]() if windows

primitive _LauncherConsole
  fun restore(env: Env) =>
    ifdef windows then
      // Pony enables VT processing before Main receives the caller's streams.
      try
        let mode = _AgyCommand._var(env, "ZML_LAUNCH_OUTPUT_MODE").u32()?
        @SetConsoleMode(@GetStdHandle(U32(-11)), mode)
      end
      try
        let mode = _AgyCommand._var(env, "ZML_LAUNCH_ERROR_MODE").u32()?
        @SetConsoleMode(@GetStdHandle(U32(-12)), mode)
      end
    end

primitive _WindowsCodex
  fun start(env: Env, codex: String, thread: String): String ? =>
    ifdef windows then
      if @zml_codex_console() == 0 then
        _Output.status("Cannot install the Codex console control handler.")
        error
      end
      let exe = env.args(0)?
      let token = ToHexString(RandBytes(32)?)
      let digest = ToHexString(SHA256(token)?)
      let name = "ZULIP_CODEX_LOCAL_TOKEN"
      if @SetEnvironmentVariableA(name.cstring(), Pointer[U8]) == 0 then
        // Windows also reports failure when the variable was already absent.
        if @GetLastError() != 203 then error end
      end
      let server: Array[String] val =
        [exe; "--codex-discover"; "arg=" + codex; digest]
      let endpoint = _line(exe, server, 16_000_000_000)?
      if endpoint == "" then
        _Output.status("Codex did not announce its loopback address.")
        error
      end
      let prefix = "ws://127.0.0.1:"
      if not endpoint.at(prefix) then error end
      let port = endpoint.trim(prefix.size()).u16()?
      if (port == 0) or ((prefix + port.string()) != endpoint) then error end
      if @SetEnvironmentVariableA(name.cstring(), token.cstring()) == 0 then
        error
      end
      let worker: Array[String] val =
        [exe; "--codex-worker"; endpoint; thread]
      if _line(exe, worker, 27_000_000_000)? != "ready" then
        _Output.status("The Zulip observer did not initialize its connection.")
        error
      end
      endpoint
    else error end

  fun _line(exe: String, args: Array[String] val, timeout: U64): String ? =>
    ifdef windows then
      let line = _WinArg.line(args)
      let fd = @zml_launch_hidden(exe.cstring(), line.cstring(), 0)
      if fd < 0 then error end
      let result = _CodexLauncher._line(fd, timeout)
      @_close(fd)
      result
    else error end

  fun discover(env: Env) =>
    ifdef windows then
      try
        let codex = env.args(2)?.trim(4)
        let digest = env.args(3)?
        let args: Array[String] val =
          [ codex; "app-server"; "--listen"; "ws://127.0.0.1:0"; "--ws-auth"
            "capability-token"; "--ws-token-sha256"; digest]
        let line = _WinArg.line(args)
        let fd = @zml_launch_hidden(codex.cstring(), line.cstring(), 1)
        if fd < 0 then error end
        let scan: _EndpointScan ref = _EndpointScan
        let data = Array[U8] .> undefined(16384)
        var found = false
        while true do
          let n = @_read(fd, data.cpointer(), data.size().u32())
          if n <= 0 then
            if not found then
              try _Output.notice(scan.finish()?) end
            end
            break
          elseif not found then
            try
              let url = scan.read(data, n.usize())?
              _Output.notice(url)
              @_close(1)
              found = true
            end
          end
        end
        @_close(fd)
      else env.exitcode(1) end
    else env.exitcode(1) end

class _EndpointScan
  var _matched: USize = 0
  embed _port: String ref = String(5)

  fun ref read(data: Array[U8] box, size: USize): String ? =>
    let prefix = "ws://127.0.0.1:"
    for i in Range[USize].till(0, size) do
      let c = data(i)?
      if _matched == prefix.size() then
        if (c >= '0') and (c <= '9') then
          if _port.size() < 6 then _port.push(c) end
          continue
        end
        try return finish()? end
        _port.clear()
        _matched = 0
      end
      if prefix(_matched)? == c then _matched = _matched + 1
      elseif c == 'w' then _matched = 1
      else _matched = 0 end
    end
    error

  fun finish(): String ? =>
    let port = _port.u16()?
    if (port == 0) or (port.string() != _port) then error end
    "ws://127.0.0.1:" + _port
