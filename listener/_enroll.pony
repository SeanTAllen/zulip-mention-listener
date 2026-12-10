use "collections"
use "crypto"
use "files"
use "json"

use @zml_enroll_input[USize](data: Pointer[U8] tag, capacity: USize)

use @zml_enroll_same_directory[I32](a: Pointer[U8] tag, b: Pointer[U8] tag)
  if windows

primitive _EnrollCommand
  fun apply(env: Env) =>
    let usage =
      "Usage: zulip-enroll setup [user@host] | " +
        "zulip-enroll [--session ID] [--] \"Display name\" | " +
        "zulip-enroll [--session ID] --import-profile USER_ID < private-zuliprc"
    try
      let count = env.args(2)?.usize()?
      let positional = Array[String]
      var id: (String | None) = None
      var imported_id: (I64 | None) = None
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
          if (opt != "--import-profile") and
            ((opt.size() < 3) or not "--session".at(opt))
          then error end
          let value =
            if equals_at < arg.size() then arg.trim(equals_at + 1)
            else
              i = i + 1
              if i > count then error end
              let value = _LauncherArg(env, i)?
              if _option_like(value) then error end
              value
            end
          if opt == "--import-profile" then
            if imported_id isnt None then error end
            imported_id = _Profiles.user_id(value)?
          else id = value end
        elseif not literal and _option_like(arg) then error
        else positional.push(arg) end
        i = i + 1
      end
      let name =
        if imported_id is None then positional(0)?
        elseif positional.size() == 0 then ""
        else error end
      if name == "setup" then
        if (id isnt None) or (positional.size() > 2) then error end
        let host = try positional(1)? else "" end
        _EnrollSetup(env, if host == "" then "sean@pony-services" else host end)
      else
        if (imported_id is None) and (positional.size() != 1) then error end
        let explicit = try id as String else "" end
        if (imported_id isnt None) and (id isnt None) and
          (explicit.size() == 0)
        then error end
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
        match imported_id
        | let expected: I64 =>
          let bytes = recover iso Array[U8].init(0, 8193) end
          let size = @zml_enroll_input(bytes.cpointer(), bytes.size())
          if size == 0 then
            _Output.status("Redirect a private profile of at most 8192 bytes.")
            env.exitcode(1)
            return
          end
          bytes.truncate(size)
          try
            let profile = _Profiles.parse(String.from_array(consume bytes))?
            _EnrollSession(env, name, session, (expected, profile))
          else
            _Output.status("Check the [api] section of the source profile.")
            env.exitcode(1)
          end
        else _EnrollSession(env, name, session) end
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

  new create(
    env: Env,
    name: String,
    session: String,
    handoff: ((I64, _Profile) | None) = None)
  =>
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
      let digest = _EnrollText.digest(session)?
      let dir = Path.join(sessions, digest)
      _reason = "Check the session directory and restrict profile access."
      store.dir(sessions)?
      store.dir(dir)?
      store.lock(Path.join(dir, "lock"))?
      let capability = Path.join(dir, "capability")
      _profile = Path.join(dir, "zuliprc")
      let prior = store.file(_profile, true)?
      _reason = "Restore the original capability and restrict read access."
      let has_cap = store.file(capability, true)?
      _reason = "Restore the original session zuliprc."
      let previous = if prior then store.read(_profile)? else "" end
      let imported = if prior then _Profiles.imported_id(previous)? end
      ifdef windows then
        if ((handoff isnt None) or (imported isnt None)) and
          not session.at("explicit:")
        then
          let home = _AgyCommand._var(env, "HOME")
          let native_home = _AgyCommand._home_dir(env)
          if (home.size() > 0) and (Path.clean(home) != Path.clean(native_home))
          then
            _reason = "Check for a conflicting session profile under HOME."
            let alt = Path.join(home, ".config/pony-zulip/sessions/" + digest)
            let path = Path.join(alt, "zuliprc")
            if (store.state(path, true)? != 0) and
              (@zml_enroll_same_directory(alt.cstring(), dir.cstring()) == 0)
            then error end
          end
        end
      end
      match handoff
      | (let expected: I64, let source: _Profile) =>
        _reason = "This session already belongs to a different enrollment."
        if has_cap or (prior and (imported isnt expected)) then error end
        if prior then
          (let site, let email) = _Profiles.identity(previous)?
          if (site != source.site) or (email != source.email) then error end
        end
        _reason = "Cannot verify the imported bot against the configured site."
        _EnrollImport.verify(source, route.site, domain, expected)?
        let contents: String =
          "[api]\nsite=" + source.site + "\nemail=" + source.email +
          "\nkey=" + source.key + "\nlistener_imported_user_id=" +
          expected.string() + "\n"
        _reason = "Cannot save the verified bot profile."
        store.save(_profile, contents)?
        store.unlock()
        _Output.notice(_profile)
        return
      end
      if imported isnt None then
        _reason = "Check the imported profile and the configured Zulip site."
        let saved = _Profiles.parse(previous)?
        if has_cap or not _EnrollImport.valid(saved, route.site, domain) then
          error
        end
        store.unlock()
        _Output.notice(_profile)
        return
      end
      _reason = "Restore the original capability and restrict read access."
      if not has_cap then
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
        (let site, let email) = _Profiles.identity(previous)?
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

primitive _EnrollImport
  fun valid(p: _Profile, site: String, domain: String): Bool =>
    (p.site == site) and (p.ca is None) and
      _EnrollText.email(p.email, domain) and _EnrollText.api_key(p.key)

  fun verify(p: _Profile, site: String, domain: String, expected: I64) ? =>
    if not valid(p, site, domain) or
      ((p.imported_id isnt None) and (p.imported_id isnt expected))
    then error end
    (let status, let body) =
      _Transport(
        p,
        _Verify.path(),
        None,
        false,
        None where total_seconds = 30, max_bytes = 1024 * 1024)
    if (status as I32) != 200 then error end
    let user = _EnrollText.json(body)?
    if ((user("result")? as String) != "success") or
      (user("is_bot")? isnt true) or
      ((user.get_or_else("email", p.email) as String) != p.email) or
      (_Number(user("user_id")?, 1)? != expected)
    then error end
