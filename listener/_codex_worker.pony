use "backpressure"
use "crypto"
use "files"
use "json"
use "process"
use "time"

actor _CodexWorker
  let _env: Env
  let _timers: Timers = Timers
  var _peer: (_CodexPeer | None) = None

  new create(env: Env, endpoint: String, resume_id: String) =>
    _env = env
    try
      _peer = _CodexPeer.create(env, this, endpoint, resume_id)?
      pump()
    else
      env.err.print("Cannot connect to the private Codex app-server.")
      env.exitcode(1)
    end

  be pump() =>
    try
      let peer = _peer as _CodexPeer
      try
        if peer.pump()? then pump()
        else
          _timers(Timer(recover iso _CodexTick(this) end, peer.delay))
        end
      else _stop(peer) end
    end

  be lines(data: Array[U8] val) =>
    try
      let peer = _peer as _CodexPeer
      try peer.lines(data)? else _stop(peer) end
    end

  be listener_done() =>
    try (_peer as _CodexPeer).ended = true end

  fun ref _stop(peer: _CodexPeer) =>
    peer.dispose()
    _peer = None
    _timers.dispose()
    _env.exitcode(1)

class _CodexTick is TimerNotify
  let _worker: _CodexWorker

  new create(worker: _CodexWorker) => _worker = worker

  fun ref apply(timer: Timer, count: U64): Bool => _worker.pump(); false

class _CodexOutput is ProcessNotify
  let _worker: _CodexWorker
  let _err: OutStream

  new iso create(worker: _CodexWorker, err: OutStream) =>
    _worker = worker
    _err = err

  fun ref stdout(process: ProcessMonitor ref, data: Array[U8] iso) =>
    _worker.lines(consume data)

  fun ref stderr(process: ProcessMonitor ref, data: Array[U8] iso) =>
    _err.write(consume data)

  fun ref failed(process: ProcessMonitor ref, err: ProcessError) =>
    _err.print("Zulip listener monitor failed: " + err.error_type.string())
    _worker.listener_done()

  fun ref dispose(process: ProcessMonitor ref, status': ProcessExitStatus) =>
    _worker.listener_done()

class _CodexPeer is _CodexFrameSink
  let _env: Env
  let _worker: _CodexWorker
  let _resume: String
  let _socket: _CodexSocket
  let _upgrade: _CodexUpgrade
  embed _frames: _CodexFrames = _CodexFrames
  embed _header: String ref = String
  var _upgraded: Bool = false
  var _doc: _CodexDocument = _CodexDocument
  var _out: Array[U8] val
  var _sent: USize = 0
  var _next: (Array[U8] val | None) = None
  var _pong: (Array[U8] val | None) = None
  var _initialized: Bool = false
  var _announce: Bool = false
  var _ready: Bool = false
  var _thread: String = ""
  var _child: (ProcessMonitor | None) = None
  var _number: I64 = 1
  var _deadline: U64
  var _pending: Bool = false
  var _reason: String = "Cannot complete the Codex handshake."
  var _line: String iso = recover String end
  var _notice: (String | None) = None
  var ended: Bool = false
  var delay: U64 = 1_000_000

  new create(
    env: Env,
    worker: _CodexWorker,
    endpoint: String,
    resume_id: String) ?
  =>
    _env = env
    _worker = worker
    _resume = resume_id
    if (resume_id != "") and not _ThreadUUID(resume_id) then error end
    let start = Time.nanos()
    _socket = _CodexSocket.create(endpoint)?
    _upgrade = _CodexUpgrade.create()?
    let host: String =
      ifdef windows then endpoint.substring(5) else "localhost" end
    let token: String =
      ifdef windows then Listener._var(env, "ZULIP_CODEX_LOCAL_TOKEN")
      else "" end
    ifdef windows then if token == "" then error end end
    _out = _upgrade.request(host, token)?
    _deadline =
      start + ifdef windows then 20_000_000_000 else 10_000_000_000 end

  fun ref pump(): Bool ? =>
    if (_deadline != 0) and (Time.nanos() >= _deadline) then
      _reason =
        if _pending then "Timed out waiting for the Codex acknowledgment."
        else "Timed out initializing the Codex connection." end
      error
    end
    if _ready and (_thread != "") and (_child is None) then _start_child()? end
    if _notice isnt None then
      let notice = (_notice = None) as String
      _number = _number + 1
      _queue(_CodexRequest(_number, _thread, notice)?)?
      _pending = true
      _deadline = Time.nanos() + 20_000_000_000
    elseif ended and not _pending then
      _reason = "The Zulip listener exited."
      error
    end
    if _sent == _out.size() then
      if _announce and (_next is None) then
        _ready = true
        _announce = false
        _deadline = 0
        _Output.notice("ready")
        _reason = "Lost the Codex connection or received an invalid event."
      end
      match _next = None
      | let packet: Array[U8] val => _out = packet; _sent = 0
      else
        match _pong = None
        | let pong: Array[U8] val => _out = pong; _sent = 0
        end
      end
    end
    if _sent < _out.size() then
      delay = 1_000_000
      _sent = _sent + _socket.write(_out, _sent)?
    end
    var reads: USize = 0
    while reads < 16 do
      match \exhaustive\ _socket.read()?
      | let data: Array[U8] val =>
        delay = 1_000_000
        if _upgraded then _frames.feed(data, this)?
        else _upgrade_bytes(data)? end
        reads = reads + 1
      | None =>
        delay = (delay * 2).min(125_000_000)
        return false
      end
    end
    true

  fun ref _upgrade_bytes(data: Array[U8] val) ? =>
    for (i, c) in data.pairs() do
      if _header.size() >= 16384 then error end
      _header.push(c)
      if (c == '\n') and _header.at("\r\n\r\n", -4) then
        let header: String = _header.clone()
        if not _upgrade.validate(header) then error end
        _upgraded = true
        _queue("{\"id\":1,\"method\":\"initialize\",\"params\":{" +
          "\"clientInfo\":{\"name\":\"zulip-codex\",\"version\":\"1\"}," +
          "\"capabilities\":{\"experimentalApi\":true}}}")?
        _frames.feed(data.trim(i + 1), this)?
        return
      end
    end

  fun ref _queue(text: String) ? =>
    if _next isnt None then error end
    _next = _CodexFrame(1, text.array())?

  fun ref text_chunk(data: Array[U8] val, last: Bool) ? =>
    _doc.feed(data)?
    if not last then return end
    let fields = _doc.finish()?
    _doc = _CodexDocument
    if not _initialized then
      match fields.reply(1)?
      | true =>
        _initialized = true
        _queue("{\"method\":\"initialized\"}")?
        _announce = true
      | false => error
      end
    elseif _thread == "" then
      match fields.select_thread(_resume)?
      | let thread: String => _thread = thread
      end
    elseif _pending then
      match fields.reply(_number)?
      | true =>
        _pending = false
        _deadline = 0
        try (_child as ProcessMonitor).write("+") end
      | false =>
        _pending = false
        _reason =
          "Codex rejected the notice" +
          try " (error " + (fields.code as String) + ")." else "." end
        error
      end
    end

  fun ref control(opcode: U8, data: Array[U8] val) ? =>
    match opcode
    | 9 => _pong = _CodexFrame(10, data)?
    | 8 => error
    end

  fun ref _start_child() ? =>
    let path = _env.args(0)?
    let vars = recover iso Array[String] end
    for entry in _env.vars.values() do
      let name = entry.lower()
      if not (name.at("zulip_codex_local_token=") or
        name.at("zml_codex_pipe_credit="))
      then
        vars.push(entry)
      end
    end
    vars.push("ZML_CODEX_PIPE_CREDIT=1")
    // CreateProcess gets the full executable path separately. Pony 0.78.2
    // splits an argv[0] that contains spaces when it builds the command line.
    let program = ifdef windows then "zulip-mention-listener.exe" else path end
    let args: Array[String] val = [program; "--codex"; _thread]
    match \exhaustive\
      StartProcess(
        StartProcessAuth(_env.root),
        ApplyReleaseBackpressureAuth(_env.root),
        _CodexOutput(_worker, _env.err),
        FilePath(FileAuth(_env.root), path),
        args,
        consume vars)
    | let child: ProcessMonitor =>
      _child = child
      child.write("+")
    | let failure: ProcessError =>
      _reason = "Cannot start the Zulip listener: " + failure.string()
      error
    end

  fun ref lines(data: Array[U8] val) ? =>
    for c in data.values() do
      if c == '\n' then
        _line.rstrip("\r")
        let line: String = _line = recover String end
        if line.at("Zulip mention: https://") or
          line.at("Zulip topic reply: https://")
        then
          if _pending or (_notice isnt None) then
            _reason = "The listener delivered a notice without permission."
            error
          end
          _notice = line
        else
          _env.err.print(line)
        end
      elseif _line.size() >= 65536 then
        _reason = "The Zulip listener returned an oversized notice."
        error
      else
        _line.push(c)
      end
    end

  fun ref dispose() =>
    _socket.dispose()
    try (_child as ProcessMonitor).dispose() end
    _env.err.print(_reason)
    if _pending then
      _env.err.print("Codex did not acknowledge the notice. " +
        "It may already be queued.")
    end
    if _ready then
      let bound = if _thread == "" then _resume else _thread end
      if bound != "" then
        _env.err.print("Zulip forwarding stopped. After exit, start the " +
          "same launcher with resume " + bound + " to listen again.")
      else
        let command =
          ifdef windows then "$env:CODEX_THREAD_ID"
          else "printenv CODEX_THREAD_ID" end
        _env.err.print("Zulip forwarding stopped before thread selection. " +
          "Ask Codex to run " + command + " to get the resume UUID.")
      end
    end

primitive _CodexRequest
  fun apply(number: I64, thread: String, notice: String): String ? =>
    let bytes = RandBytes(16)?
    let uuid = recover iso String(36) end
    for (i, value) in bytes.pairs() do
      match i
      | 4 | 6 | 8 | 10 => uuid.push('-')
      end
      let b =
        match i
        | 6 => (value and 15) or 0x40
        | 8 => (value and 63) or 0x80
        else value end
      uuid.push("0123456789abcdef"((b >> 4).usize())?)
      uuid.push("0123456789abcdef"((b and 15).usize())?)
    end
    let input = JSONObject.update("type", "text").update("text", notice)
      .update("text_elements", JSONArray)
    let params = JSONObject.update("threadId", thread)
      .update("clientUserMessageId", consume uuid)
      .update("input", JSONArray.push(input))
    JSONObject.update("id", number).update("method", "thread/queue/add")
      .update("params", params).print()
