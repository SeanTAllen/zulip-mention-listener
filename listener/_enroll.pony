use "collections"
use "crypto"
use "files"
use "json"

primitive _EnrollCommand
  fun apply(env: Env) =>
    let usage =
      "Usage: zulip-enroll setup [user@host] | " +
        "zulip-enroll [--session ID] [--] \"Display name\""
    try
      let count = env.args(2)?.usize()?
      let positional = Array[String]
      var id: (String | None) = None
      var literal = false
      var i: USize = 1
      while i <= count do
        let arg = _LauncherArg(env, i)?
        if not literal and (arg == "--") then literal = true
        elseif not literal and ((arg == "-h") or
          ((arg.size() > 2) and "--help".at(arg)))
        then
          _Output.notice(usage)
          _Output.notice("A bare setup host uses the SSH login sean.")
          return
        elseif not literal and arg.at("--") then
          let equals_at = try arg.find("=")?.usize() else arg.size() end
          let opt = arg.trim(0, equals_at)
          if (opt.size() < 3) or not "--session".at(opt) then error end
          if equals_at < arg.size() then id = arg.trim(equals_at + 1)
          else
            i = i + 1
            if i > count then error end
            let value = _LauncherArg(env, i)?
            if _option_like(value) then error end
            id = value
          end
        elseif not literal and _option_like(arg) then error
        else positional.push(arg) end
        i = i + 1
      end
      let name = positional(0)?
      if name == "setup" then
        if (id isnt None) or (positional.size() > 2) then error end
        let host = try positional(1)? else "" end
        _EnrollSetup(env, if host == "" then "sean@pony-services" else host end)
      else
        if positional.size() != 1 then error end
        let explicit = try id as String else "" end
        let codex = _AgyCommand._var(env, "CODEX_THREAD_ID")
        let claude = _AgyCommand._var(env, "CLAUDE_CODE_SESSION_ID")
        let session: String =
          if explicit.size() > 0 then "explicit:" + explicit
          elseif codex.size() > 0 then "codex:" + codex
          elseif claude.size() > 0 then "claude:" + claude
          else
            _Output.status("Pass --session with an ID to reuse on resume.")
            env.exitcode(1)
            return
          end
        _EnrollSession(env, name, session)
      end
    else _Output.status(usage); env.exitcode(2) end

  fun _option_like(arg: String): Bool =>
    if not arg.at("-") or (arg == "-") then return false end
    try
      var point = false
      for i in Range[USize].till(1, arg.size()) do
        let c = arg(i)?
        if (c == '.') and not point and (i < (arg.size() - 1)) then
          point = true
        elseif (c < '0') or (c > '9') then return true end
      end
      false
    else true end

primitive _EnrollBroker
  fun apply(
    env: Env,
    owner: _EnrollClient,
    store: _EnrollStore,
    route: _EnrollRoute,
    request: JSONObject) ?
  =>
    let label: String = "pin-" + _EnrollText.digest(route.host_key)?
    let pin = Path.join(store.root, label)
    let entry: String = "pony-zulip-enrollment " + route.host_key + "\n"
    if not store.file(pin)? or (store.read(pin)? != entry) then
      store.save(pin, entry)?
    end
    let key = Path.join(store.root, "enrollment-key")
    if not store.file(key, true)? then error end
    let args: Array[String] val =
      [ "ssh"; "-F"; "none"; "-T"; "-o"
      "BatchMode=yes"; "-o"; "IdentitiesOnly=yes"; "-o"; "IdentityAgent=none"
      "-o"; "StrictHostKeyChecking=yes"; "-o"; "ConnectTimeout=8"; "-o"
      "GlobalKnownHostsFile=none"; "-o"; "HostKeyAlias=pony-zulip-enrollment"
      "-o"; "HostKeyAlgorithms=ssh-ed25519"; "-o"
      "UserKnownHostsFile=" + label; "-i"; "enrollment-key"
      "zulip-enroll@" + route.host]
    let input: String = request.print()
    _EnrollProcess(env, owner, "ssh", args, input where cwd = store.root)?

actor _EnrollSession is _EnrollClient
  let _env: Env
  var _store: (_EnrollStore | None) = None
  var _route: (_EnrollRoute | None) = None
  var _profile: String = ""
  var _expected: (String | None) = None
  var _reason: String = "Cannot open the enrollment directory."

  new create(env: Env, name: String, session: String) =>
    _env = env
    try
      let store = _EnrollStore(env)?
      _store = store
      _reason = "Run zulip-enroll setup first. Check the saved endpoint."
      let endpoint = store.read(Path.join(store.root, "endpoint.json"))?
      let route = _EnrollRoute(_EnrollText.json(endpoint)?, true)?
      _route = route
      let domain = _EnrollText.domain(route.site)?
      let sessions = Path.join(store.root, "sessions")
      let dir = Path.join(sessions, _EnrollText.digest(session)?)
      _reason = "Check the session directory and restrict profile access."
      store.dir(sessions)?
      store.dir(dir)?
      store.lock(Path.join(dir, "lock"))?
      let capability = Path.join(dir, "capability")
      _profile = Path.join(dir, "zuliprc")
      let prior = store.file(_profile, true)?
      _reason = "Restore the original capability and restrict read access."
      if not store.file(capability, true)? then
        if prior then error end
        store.save(capability, ToHexString(RandBytes(32)?))?
      end
      let cap = store.read(capability)?
      if not _EnrollText.hex(cap, 64) then error end
      let target = JSONObject.update("environment", route.environment)
        .update("site", route.site)
      var request = JSONObject.update("name", name).update("capability", cap)
        .update("target", target)
      if prior then
        _reason = "Restore the original session zuliprc."
        (let site, let email) = _Profiles.identity(store.read(_profile)?)?
        if (site != route.site) or not _EnrollText.email(email, domain) then
          error
        end
        _expected = email
        request = request.update("expected_email", email)
      end
      _reason =
        if _EnrollText.display_name(name) then
          "Cannot enroll this session with the configured SSH broker."
        else
          "Enrollment failed. Check the display name rules for this broker."
        end
      _EnrollBroker(env, this, store, route, request)?
    else _fail() end

  be result(output: (String | None)) =>
    try
      let raw = output as String
      _reason = "The broker returned an invalid bot profile."
      let obj = _EnrollText.json(raw)?
      let route = _route as _EnrollRoute
      let site = obj("site")? as String
      let email = obj("email")? as String
      let key = obj("key")? as String
      if (site != route.site) or
        not _EnrollText.email(email, _EnrollText.domain(site)?) or
        not _EnrollText.api_key(key)
      then error end
      match _expected
      | let old: String if old != email => error
      end
      let store = _store as _EnrollStore
      _reason = "Cannot save the verified bot profile."
      let profile: String =
        "[api]\nsite=" + site + "\nemail=" + email + "\nkey=" + key + "\n\n"
      store.save(_profile, profile)?
      store.unlock()
      _Output.notice(_profile)
    else _fail() end

  fun ref _fail() =>
    match _store
    | let s: _EnrollStore => s.unlock()
    end
    _Output.status(_reason)
    _env.exitcode(1)
