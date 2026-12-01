use "../listener"

actor Main
  new create(env: Env) => Listener(env)

  fun @runtime_override_defaults(options: RuntimeOptions) =>
    options.ponymaxthreads = 1
