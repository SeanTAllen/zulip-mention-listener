use "collections"
use "files"
use "json"

primitive _Generate
primitive _Derive
primitive _RegisterEnvironment
primitive _Check

actor _EnrollSetup is _EnrollClient
  let _env: Env
  var _stage: (_Generate | _Derive | _RegisterEnvironment | _Check) = _Derive
  var _store: (_EnrollStore | None) = None
  var _previous: (_EnrollRoute | None) = None
  var _registered: (_EnrollRoute | None) = None
  var _user: String = "sean"
  var _alias: String = ""
  var _saved_key: (String | None) = None
  var _public: String = ""
  var _key: String = ""
  var _temp: String = ""
  var _reason: String = "Use an SSH host or alias, optionally with user@."

  new create(env: Env, destination: String) =>
    _env = env
    try
      let parts = destination.split("@")
      if parts.size() == 1 then _alias = parts(0)?
      elseif parts.size() == 2 then _user = parts(0)?; _alias = parts(1)?
      else error end
      for word in [_user; _alias].values() do
        if not _EnrollText.alnum(word(0)?) then error end
        for c in word.values() do
          if not (_EnrollText.alnum(c) or (c == '.') or (c == '_') or
            (c == '-'))
          then error end
        end
      end
      _reason = "Cannot open the private environment directory."
      let store = _EnrollStore(env)?
      _store = store
      store.lock(Path.join(store.root, "setup.lock"))?
      let endpoint = Path.join(store.root, "endpoint.json")
      _key = Path.join(store.root, "enrollment-key")
      _reason = "Restore the enrollment key and endpoint. Restrict key access."
      if store.file(endpoint)? then
        let obj = _EnrollText.json(store.read(endpoint)?)?
        _previous = _EnrollRoute(obj, true)?
        _saved_key = _EnrollText.key(obj("enrollment_key")? as String)?
      end
      if store.file(_key, true)? then _derive()?
      else
        if (_previous isnt None) or store.file(_key + ".pub")? or
          (store.state(Path.join(store.root, "sessions"))? != 0)
        then error end
        _reason = "Cannot generate the environment's enrollment key."
        _temp = store.scratch_dir()?
        let file = Path.join(_temp, "key")
        _stage = _Generate
        let args: Array[String] val =
          ["ssh-keygen"; "-q"; "-t"; "ed25519"; "-N"; ""; "-f"; file]
        _EnrollProcess(env, this, "ssh-keygen", args)?
      end
    else _fail() end

  fun ref _derive() ? =>
    _stage = _Derive
    _reason = "Cannot read the original Ed25519 enrollment key."
    let args: Array[String] val = ["ssh-keygen"; "-y"; "-P"; ""; "-f"; _key]
    _EnrollProcess(_env, this, "ssh-keygen", args)?

  be result(output: (String | None)) =>
    try
      let raw = output as String
      let store = _store as _EnrollStore
      match \exhaustive\ _stage
      | _Generate =>
        let file = Path.join(_temp, "key")
        if not store.file(file, true)? then error end
        store.replace(file, _key)?
        _cleanup()
        _derive()?
      | _Derive =>
        _reason = "Restore the enrollment keys for the saved identity."
        _public = _EnrollText.key(raw, true)?
        if store.file(_key + ".pub")? then
          if _EnrollText.key(store.read(_key + ".pub")?, true)? != _public then
            error
          end
        end
        match _saved_key
        | let key: String if key != _public => error
        end
        _stage = _RegisterEnvironment
        _reason = "SSH registration failed. Verify the host and login."
        let args: Array[String] val =
          [ "ssh"; "-T"; "-S"; "none"; "-o"; "StrictHostKeyChecking=yes"
          "-o"; "ClearAllForwardings=yes"; "-o"; "ForwardAgent=no"; "-o"
          "ForwardX11=no"; "-o"; "ConnectTimeout=10"; "-l"; _user; _alias
          "pony-zulip-register-environment" ]
        _EnrollProcess(_env, this, "ssh", args, _public + "\n", true)?
      | _RegisterEnvironment =>
        _reason = "The registration service returned an invalid route."
        let route = _EnrollRoute(_EnrollText.json(raw)?, false)?
        _registered = route
        _stage = _Check
        _reason = "The SSH broker could not verify this route."
        let request = JSONObject.update("operation", "check")
        _EnrollBroker(_env, this, store, route, request)?
      | _Check =>
        let route = _registered as _EnrollRoute
        let check = _EnrollText.json(raw)?
        let site = check("site")? as String
        _EnrollText.domain(site)?
        if ((check("service")? as String) != "zulip-enrollment") or
          ((check("environment")? as String) != route.environment)
        then error end
        _reason = "Restore the original environment and Zulip site."
        match _previous
        | let old: _EnrollRoute =>
          if (old.site != site) or (old.environment != route.environment) then
            error
          end
        end
        _reason = "Cannot save the verified enrollment route."
        let obj = JSONObject.update("host", route.host)
          .update("host_key", route.host_key)
          .update("environment", route.environment)
          .update("site", site).update("enrollment_key", _public)
        store.save(_key + ".pub", _public + "\n")?
        store.save(Path.join(store.root, "endpoint.json"), obj.print() + "\n")?
        store.unlock()
        _Output.notice("Environment " + route.environment + " is ready for " +
          site + ".")
      end
    else _fail() end

  fun ref _cleanup() =>
    if _temp == "" then return end
    try
      let store = _store as _EnrollStore
      let file = Path.join(_temp, "key")
      FilePath(store.auth, file).remove()
      FilePath(store.auth, file + ".pub").remove()
      @zml_enroll_remove_dir(_temp.cstring())
    end
    _temp = ""

  fun ref _fail() =>
    _cleanup()
    match _store
    | let store: _EnrollStore => store.unlock()
    end
    _Output.status(_reason)
    _env.exitcode(1)
