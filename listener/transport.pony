use "lib:zml"
use "lib:curl"
use "lib:ssl"
use "lib:crypto"
use "lib:xml2"

use @getenv[Pointer[U8]](name: Pointer[U8] tag)
use @zml_request[I32](url: Pointer[U8] tag, auth: Pointer[U8] tag,
  form: Pointer[U8] tag, proxy: Pointer[U8] tag, ca_file: Pointer[U8] tag,
  ca_dir: Pointer[U8] tag, clear_ca_dir: I32, native_ca: I32,
  agent: Pointer[U8] tag, connect_seconds: ILong, stall_seconds: ILong,
  min_rate: ILong, total_seconds: ILong,
  append: @{(Pointer[U8], USize, USize, _Response ref): USize},
  accept: @{(_Response ref, I32): I32},
  state: _Response ref, bound: I32,
  progress: @{(_BindingProgress ref, I64, I64, I64, I64): I32},
  selection: (_BindingProgress | None), http: Pointer[I32])
use @zml_write_line[None](diagnostic: I32, text: Pointer[U8] tag)
use @zml_watch_stdout[I32]()

primitive _Interrupted
type _RequestStatus is (I32 | _Interrupted | _Failure)

primitive _Transport
  fun apply(
    profile: _Profile,
    target: String,
    form: (String | None),
    read_bad_request: Bool,
    selection: (_BindingSelection | None),
    total_seconds: ILong = 0,
    max_bytes: USize = USize.max_value())
    : (_RequestStatus, String)
  =>
    let url: String = profile.site + "/api/v1/" + target
    let proxy: String =
      match _env("https_proxy")
      | let lower: String => lower
      else
        match _env("HTTPS_PROXY")
        | let upper: String => upper
        else "" end
      end
    let ca_file =
      match profile.ca
      | let file: String => file
      else _nonempty_env("SSL_CERT_FILE") end
    let ca_dir = if profile.ca is None then _nonempty_env("SSL_CERT_DIR") end
    let native_ca: I32 =
      ifdef windows then
        if (ca_file is None) and (ca_dir is None) then 1 else 0 end
      else 0 end
    var result: _RequestStatus = _Interrupted
    let body: String =
      recover val
        let response = _Response(read_bad_request, max_bytes)
        let progress =
          match selection
          | let s: _BindingSelection => _BindingProgress(s)
          end
        var http: I32 = 0
        let transfer =
          @zml_request(
            url.cstring(),
            profile.authorization.cstring(),
            _pointer(form),
            proxy.cstring(),
            _pointer(ca_file),
            _pointer(ca_dir),
            if profile.ca is None then 0 else 1 end,
            native_ca,
            "zulip-mention-listener/0.1".cstring(),
            90,
            90,
            1,
            total_seconds,
            addressof _Response._write,
            addressof _Response._accept,
            response,
            if selection is None then 0 else 1 end,
            addressof _Transport._changed,
            progress,
            addressof http)
        result = response.finish(transfer, http)
        response.body
      end
    (result, body)

  fun _env(name: String): (String | None) =>
    recover val
      let value = @getenv(name.cstring())
      if not value.is_null() then String.copy_cstring(value) end
    end

  fun _nonempty_env(name: String): (String | None) =>
    match _env(name)
    | let s: String if s.size() > 0 => s
    end

  fun _pointer(value: (String | None)): Pointer[U8] tag =>
    match value
    | let s: String => s.cstring()
    else Pointer[U8]
    end

  fun @_changed(
    progress: _BindingProgress ref,
    dl_total: I64,
    dl_now: I64,
    ul_total: I64,
    ul_now: I64)
    : I32
  =>
    if progress.changed() then 1 else 0 end

class _Response
  let body: String ref = String
  let _read_bad_request: Bool
  let _max_bytes: USize

  new create(read_bad_request: Bool, max_bytes: USize = USize.max_value()) =>
    _read_bad_request = read_bad_request
    _max_bytes = max_bytes

  fun wants_body(status: I32): Bool =>
    (status < 300) or (status == 429) or
      (_read_bad_request and (status == 400))

  fun finish(transfer: I32, http: I32): _RequestStatus =>
    match transfer
    | 0 => http
    | -2 => _Failure("Zulip TLS certificate verification failed.")
    | -3 => _Failure("Check the Zulip certificate bundle.")
    | -4 => _Failure("Cannot initialize the HTTPS client.")
    else
      if wants_body(http) then _Interrupted else http end
    end

  fun @_accept(response: _Response ref, status: I32): I32 =>
    if response.wants_body(status) then 1 else 0 end

  fun @_write(
    data: Pointer[U8],
    size: USize,
    count: USize,
    response: _Response ref)
    : USize
  =>
    let len = size * count
    if len > (response._max_bytes - response.body.size()) then return 0 end
    response.body.append(String.copy_cpointer(data, len))
    len

class _BindingProgress
  let _selected: _BindingSelection
  let _scratch: Array[U8] = _BindingBuffer()

  new create(selected: _BindingSelection) => _selected = selected

  fun ref changed(): Bool => _selected.changed(_scratch)

primitive _Output
  fun notice(line: String) => @zml_write_line(0, line.cstring())
  fun status(line: String) => @zml_write_line(1, line.cstring())
