"""
Read Zulip events and write notices for the enrolled session.
"""
use "files"

use @zml_default_home[Pointer[U8]]()
use @zml_handle_interrupt[None]()

primitive Listener
  """
  Entry point for the zulip-mention-listener command.
  """

  fun apply(env: Env) =>
    """
    Start the listener in the requested mode, or print help to stdout.
    Profile, Claude, and Codex modes write notices to stdout. Antigravity
    receives notices through its CLI. All modes write diagnostics to stderr.
    Claude and Codex also receive fatal diagnostics on stdout.
    Invalid arguments set exit status 2. A listener failure sets exit status 1.
    """
    let usage =
      "Usage: zulip-mention-listener " +
      "(--profile PATH | --claude | --codex THREAD_ID)"
    let args = env.args
    try
      if (args.size() >= 2) and (args(1)? == "--launch-codex") then
        _LauncherConsole.restore(env)
        _CodexLauncher(env)
        return
      elseif (args.size() >= 6) and (args(1)? == "--enroll-child") then
        _EnrollGuard(env)
        return
      elseif (args.size() >= 2) and (args(1)? == "--launch-enroll") then
        _LauncherConsole.restore(env)
        _EnrollCommand(env)
        return
      elseif (args.size() >= 2) and (args(1)? == "--launch-agy") then
        _LauncherConsole.restore(env)
        _AgyCommand.start(env)
        return
      elseif (args.size() == 5) and (args(1)? == "--codex-guard") then
        _CodexGuard(env)
        return
      elseif (args.size() == 4) and (args(1)? == "--codex-discover") then
        _WindowsCodex.discover(env)
        return
      elseif (args.size() == 5) and (args(1)? == "--codex-server") then
        _CodexServer(env)
        return
      end
      @zml_handle_interrupt()
      if (args.size() >= 2) and (args(1)? == "--agy-child") then
        _AgyChild(env)
        return
      end
      if (args.size() == 4) and (args(1)? == "--codex-worker") then
        _CodexWorker(env, args(2)?, args(3)?)
        return
      end
      var mode: String = ""
      var argument: String = ""
      var i: USize = 1
      while i < args.size() do
        let token = args(i)?
        let sep = try token.find("=")? else token.size().isize() end
        let name: String = token.substring(0, sep)
        let option = if _hook(name) isnt None then name else _option(name)? end
        if option == "--help" then
          if sep < token.size().isize() then error end
          _Output.notice(
            usage +
            "\n\nListen for Zulip mentions and topic replies.\n" +
            "  --profile PATH     Read the private zuliprc at PATH.\n" +
            "  --claude           Run as a Claude Code plugin monitor.\n" +
            "  --codex THREAD_ID  Print notices for the Codex launcher " +
            "or for diagnostics.")
          return
        end
        if (mode.size() > 0) and (mode != option) then error end
        mode = option
        if mode.at("--claude") then
          if sep < token.size().isize() then error end
        elseif sep < token.size().isize() then
          argument = token.substring(sep + 1)
        else
          i = i + 1
          argument = args(i)?
          if argument.at("-") and (argument != "-") then
            try argument.f64()? else error end
          end
        end
        i = i + 1
      end
      if mode.size() == 0 then error end
      if mode == "--profile" then
        _Session(env, argument, false)
        return
      end
      let hook = _hook(mode)
      if (hook is None) and (@zml_watch_stdout() != 0) then
        _Stop(env, "Cannot monitor the session output pipe.", true)
        return
      end
      let id =
        if mode.at("--claude") then
          if _var(env, "CODEX_THREAD_ID").size() > 0 then
            _Stop(
              env,
              "Start Claude with CODEX_THREAD_ID unset before enrolling.",
              true)
            return
          end
          _var(env, "CLAUDE_CODE_SESSION_ID")
        else argument end
      if id.size() == 0 then
        _Stop(env, "The harness did not provide a session ID.", true)
        return
      end
      let user = ifdef windows then _AgyCommand._home_dir(env) else "" end
      let home =
        match _lookup(env, "HOME")
        | let path: String => path
        else
          ifdef windows then user
          else recover val String.copy_cstring(@zml_default_home()) end end
        end
      if home.size() == 0 then
        _Stop(env, "Cannot locate the session's home directory.", true)
        return
      end
      let harness = if mode.at("--claude") then "claude" else "codex" end
      let hex = _EnrollText.digest(harness + ":" + id)?
      let sessions: String = home + "/.config/pony-zulip/sessions/"
      let enrolled_sessions: (String | None) =
        ifdef windows then
          if (user.size() > 0) and (user != home) then
            user + "/.config/pony-zulip/sessions/"
          end
        end
      (let profile, let alternate) =
        _SessionProfile.paths(sessions, enrolled_sessions, hex)
      let owner = _var(env, "CLAUDE_PID")
      if mode.at("--claude") and (owner.size() > 0) then
        let dir: String = home + "/.config/pony-zulip/claude-monitors"
        let file =
          try
            if not _SessionDirectory(FileAuth(env.root), dir) then error end
            _BindingFile(dir, owner)?
          else
            _Stop(env, "Cannot open the Claude session binding.", false)
            return
          end
        match hook
        | let action: _BindingAction =>
          try
            let changed = file.update(hex, action)?
            if ((mode == "--claude-resume") or
              (changed and (action is _BindingPrompt))) and
              (_SessionProfile(FileAuth(env.root), profile, alternate) is None)
            then
              _Output.notice(
                "{\"systemMessage\":\"Zulip delivery is paused. " +
                "If you moved this conversation, import its bot profile " +
                "before enrollment. Otherwise ask Claude to run " +
                "zulip-enroll with a bot display name. " +
                "Check Zulip for missed messages.\"}")
            end
          else
            _Stop(env, "Cannot update the Claude session binding.", false)
          end
        else
          try
            with directory = Directory(FilePath(FileAuth(env.root), dir))? do
              for name in directory.entries()?.values() do
                if _BindingOwner.stale(name) then
                  directory.remove(name)
                end
              end
            end
          end
          _ClaudeBinding(env, sessions, enrolled_sessions, file)
        end
        return
      end
      if hook isnt None then return end
      let credit =
        (mode == "--codex") and (_var(env, "ZML_CODEX_PIPE_CREDIT") == "1")
      _Session(env, profile, true where credit = credit, alternate = alternate)
    else
      _Output.status(usage)
      env.exitcode(2)
    end

  fun _hook(name: String): (_BindingAction | None) =>
    match name
    | "--claude-start" | "--claude-resume" => _BindingStart
    | "--claude-end" => _BindingEnd
    | "--claude-prompt" => _BindingPrompt
    end

  fun _option(name: String): String ? =>
    if name == "-h" then return "--help" end
    if (name.size() < 3) or not name.at("--") then error end
    var found: String = ""
    for option in ["--help"; "--profile"; "--claude"; "--codex"].values() do
      if option.at(name) then
        if found.size() > 0 then error end
        found = option
      end
    end
    if found.size() == 0 then error end
    found

  fun _var(env: Env, name: String, fallback: String = ""): String =>
    match _lookup(env, name)
    | let value: String => value
    else fallback end

  fun _lookup(env: Env, name: String): (String | None) =>
    let prefix: String = name + "="
    for entry in env.vars.values() do
      if entry.at(prefix) then return entry.substring(prefix.size().isize()) end
    end
    None

primitive _Stop
  fun apply(env: Env, reason: String, session: Bool) =>
    let message: String = "Zulip mention listener stopped. " + reason
    _Output.status(message)
    if session then _Output.notice(message) end
    env.exitcode(1)
