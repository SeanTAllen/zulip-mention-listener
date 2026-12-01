use "files"
use "http_client"
use "json"
use "time"

primitive _Verify
  fun path(): String => "users/me"
primitive _Register
  fun path(): String => "register"
primitive _Poll
  fun path(): String => "events"
type _Endpoint is (_Verify | _Register | _Poll)

actor _Session
  let _env: Env
  let _path: String
  let _auth: FileAuth
  let _monitor: Bool
  let _timers: Timers = Timers
  embed _backoff: _Backoff = _Backoff
  var _profile: (_Profile | None) = None
  var _id: (I64 | None) = None
  var _verify_user: Bool = true
  var _queue: (String | None) = None
  var _cursor: I64 = -1

  new create(env: Env, path: String, monitor: Bool) =>
    _env = env
    _auth = FileAuth(env.root)
    _path = path
    _monitor = monitor
    step()

  be step() =>
    let profile = match _profile
    | let p: _Profile => p
    else
      if _monitor and not (try FileInfo(FilePath(_auth, Path.canonical(_path)?))?.file else false end) then
        _later(0.25)
        return
      end
      match _Profiles.load(_auth, _path)
      | let err: _Failure => _fail(err.message); return
      | let p: _Profile => _profile = p; p
      end
    end
    var form: (String | None) = None
    let endpoint: _Endpoint = if _verify_user then
      _Verify
    elseif _queue is None then
      form = String.from_array(FormEncoder([("event_types", "[\"message\"]"); ("fetch_event_types", "[]")
        ("apply_markdown", "true"); ("narrow", "[[\"is\",\"mentioned\"]]")]))
      _Register
    else
      _Poll
    end
    let target: String = match (endpoint, _queue)
    | (_Poll, let q: String) =>
      _Poll.path() + "?" + QueryParams([("queue_id", q); ("last_event_id", _cursor.string())])
    else endpoint.path() end
    (let status, let body) = _Transport(profile, target, form, endpoint is _Poll)
    match status
    | _Interrupted => _retry()
    | let failure: _Failure => _fail(failure.message)
    | 401 => _refresh(profile)
    | 429 => _retry(_RetryAfter(body))
    | 408 => _retry()
    | let code: I32 if (code >= 500) and (code < 600) => _retry()
    | let code: I32 if (code >= 200) and (code < 300) =>
      match JSONParser.parse(body)
      | let obj: JSONObject =>
        if not _TextIs(obj.get_or_else("result", None), "success") then
          _fail("Zulip returned an unsuccessful response.")
        else
          match _success(endpoint, obj, profile)
          | let err: _Failure => _fail(err.message)
          else step()
          end
        end
      | let err: JSONParseError => _fail("Zulip returned invalid JSON.")
      else _fail("Zulip returned an unsuccessful response.")
      end
    | let code: I32 =>
      if (code == 400) and (endpoint is _Poll) then
        match JSONParser.parse(body)
        | let obj: JSONObject =>
          if _TextIs(obj.get_or_else("code", None), "BAD_EVENT_QUEUE_ID") then
            let wait = _backoff.expired()
            _queue = None
            if wait == 0 then
              _Output.notice("Zulip mention listener lost its event queue. Check Zulip for missed mentions.")
              step()
            else _later(wait) end
            return
          end
        end
      end
      _fail("Zulip rejected " + endpoint.path() + " (HTTP " + code.string() + ").")
    end

  fun ref _success(endpoint: _Endpoint, obj: JSONObject, profile: _Profile):
    (_Failure | None) =>
    try
      match endpoint
      | _Verify =>
        if obj("is_bot")? isnt true then
          return _Failure("Select the session bot's Zulip profile.")
        end
        let id = try _Number(obj("user_id")?, 1)? else return _Number.failure() end
        match _id
        | let prior: I64 if prior != id =>
          return _Failure("The refreshed Zulip profile belongs to another user.")
        end
        _id = id
        _verify_user = false
      | _Register =>
        let q = obj("queue_id")? as String
        if q.size() == 0 then return _Failure("Zulip returned an invalid event queue.") end
        _cursor = try _Number(obj("last_event_id")?, -1)? else return _Number.failure() end
        _queue = q
        _Output.status("Listening for Zulip mentions.")
      | _Poll =>
        let events = obj("events")? as JSONArray
        for value in events.values() do
          let event = value as JSONObject
          let event_id = try _Number(event("id")?, 0)? else return _Number.failure() end
          if event_id <= _cursor then continue end
          match _Notice(event, _id as I64, profile.site)
          | let err: _Failure => return err
          | let line: String => _Output.notice(line)
          end
          _cursor = event_id
        end
        _backoff.success()
      end
      None
    else
      _Failure("Zulip returned an incomplete event or response.")
    end

  fun ref _refresh(old: _Profile) =>
    match _Profiles.load(_auth, _path)
    | let err: _Failure => _fail(err.message)
    | let p: _Profile =>
      if (p.email != old.email) or (p.site != old.site) then
        _fail("The refreshed Zulip profile has a different identity.")
      elseif p.key == old.key then
        _fail("Zulip refused authentication. Refresh enrollment and restart the listener.")
      else
        _profile = p
        _verify_user = true
        step()
      end
    end

  fun ref _retry(minimum: F64 = 0) =>
    if _backoff.first() then _Output.status("Zulip connection interrupted. Retrying.") end
    _later(_backoff.retry(minimum))

  fun _later(seconds: F64) =>
    _timers(Timer(recover iso _Wake(this) end, (seconds * 1e9).u64()))

  fun _fail(message: String) =>
    _timers.dispose()
    _Stop(_env, message, _monitor)

class _Wake is TimerNotify
  let _session: _Session
  new iso create(session: _Session) => _session = session
  fun ref apply(timer: Timer, count: U64): Bool => _session.step(); false

primitive _Number
  fun apply(value: JSONValue, minimum: I64): I64 ? =>
    let n = value as I64
    if n < minimum then error end
    n

  fun failure(): _Failure => _Failure("Zulip returned an invalid numeric ID.")

primitive _RetryAfter
  fun apply(body: String): F64 =>
    try
      let obj = JSONParser.parse(body) as JSONObject
      let seconds = match obj("retry-after")?
      | let n: I64 => n.f64()
      | let n: F64 => n
      else return 0 end
      if (seconds > 0) and (seconds <= 9_223_372_036) then return seconds end
    end
    0

primitive _Notice
  fun apply(event: JSONObject, id: I64, site: String): (String | _Failure | None) =>
    try
      if not _TextIs(event("type")?, "message") then return None end
      let flags = try event("flags")? as JSONArray
        else return _Failure("Zulip returned invalid message flags.") end
      var mentioned = false
      for flag in flags.values() do
        if _TextIs(flag, "mentioned") then mentioned = true; break end
      end
      if not mentioned then return None end
      let message = event("message")? as JSONObject
      if not _TextIs(message("content_type")?, "text/html") then
        return _Failure("Zulip returned an unrendered message.")
      end
      if _Mention(id)(message("content")? as String)? then
        let mid = try _Number(message("id")?, 1)? else return _Number.failure() end
        return "Zulip mention: " + site + "/#narrow/id/" + mid.string()
      end
      None
    else
      _Failure("Zulip returned an incomplete event or response.")
    end

primitive _TextIs
  fun apply(value: JSONValue, text: String): Bool =>
    match value
    | let s: String => s == text
    else false end
