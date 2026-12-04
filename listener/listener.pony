"""
Read Zulip events and write notices for the enrolled session.
"""
use "crypto"

use @zml_default_home[Pointer[U8]]()
use @zml_handle_interrupt[None]()

primitive Listener
  """
  Entry point for the zulip-mention-listener command.
  """

  fun apply(env: Env) =>
    """
    Start the listener in the requested mode, or print help to stdout.
    The listener writes notices to stdout and diagnostics to stderr.
    Session modes also send fatal diagnostics to stdout.
    Invalid arguments set exit status 2. A listener failure sets exit status 1.
    """
    @zml_handle_interrupt()
    let usage =
      "Usage: zulip-mention-listener " +
      "(--profile PATH | --claude | --codex THREAD_ID)"
    let args = env.args
    try
      var mode: String = ""
      var argument: String = ""
      var i: USize = 1
      while i < args.size() do
        let token = args(i)?
        let sep = try token.find("=")? else token.size().isize() end
        let name: String = token.substring(0, sep)
        let option = _option(name)?
        if option == "--help" then
          if sep < token.size().isize() then error end
          _Output.notice(
            usage +
            "\n\nListen for personal Zulip mentions and topic replies.\n" +
            "  --profile PATH     Read the private zuliprc at PATH.\n" +
            "  --claude           Run as a Claude Code plugin monitor.\n" +
            "  --codex THREAD_ID  Print notices for the Codex launcher " +
            "or for diagnostics.")
          return
        end
        if (mode.size() > 0) and (mode != option) then error end
        mode = option
        if mode == "--claude" then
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
      if @zml_watch_stdout() != 0 then
        _Stop(env, "Cannot monitor the session output pipe.", true)
        return
      end
      let id =
        if mode == "--claude" then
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
      let fallback: String =
        recover val String.copy_cstring(@zml_default_home()) end
      let home = _var(env, "HOME", fallback)
      if home.size() == 0 then
        _Stop(env, "Cannot locate the session's home directory.", true)
        return
      end
      let digest = SHA256(mode.substring(2) + ":" + id)?
      let hex: String =
        recover val
          let s = String(64)
          for b in digest.values() do
            s.push("0123456789abcdef"((b >> 4).usize())?)
            s.push("0123456789abcdef"((b and 15).usize())?)
          end
          s
        end
      let path: String =
        home + "/.config/pony-zulip/sessions/" + hex + "/zuliprc"
      _Session(env, path, true)
    else
      _Output.status(usage)
      env.exitcode(2)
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
    let prefix: String = name + "="
    for entry in env.vars.values() do
      if entry.at(prefix) then return entry.substring(prefix.size().isize()) end
    end
    fallback

primitive _Stop
  fun apply(env: Env, reason: String, session: Bool) =>
    let message: String = "Zulip mention listener stopped. " + reason
    _Output.status(message)
    if session then _Output.notice(message) end
    env.exitcode(1)
