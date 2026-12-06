use "lib:zml"
use "lib:curl"
use "lib:ssl"
use "lib:crypto"
use "lib:xml2"

use @zml_request[I32](url: Pointer[U8] tag, auth: Pointer[U8] tag,
  ca: Pointer[U8] tag, form: Pointer[U8] tag, read_bad_request: I32,
  append: Pointer[None],
  body: String ref, bound: I32, check: Pointer[None],
  context: (_BindingProgress | None))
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
    selection: (_BindingSelection | None))
    : (_RequestStatus, String)
  =>
    let url: String = profile.site + "/api/v1/" + target
    var status: I32 = 0
    let response: String =
      recover val
        let progress =
          match selection
          | let s: _BindingSelection => _BindingProgress(s)
          end
        let body = String
        status =
          @zml_request(
            url.cstring(),
            profile.authorization.cstring(),
            _pointer(profile.ca),
            _pointer(form),
            if read_bad_request then 1 else 0 end,
            addressof _Transport._write,
            body,
            if selection is None then 0 else 1 end,
            addressof _Transport._changed,
            progress)
        body
      end
    let result: _RequestStatus =
      match status
      | -1 => _Interrupted
      | -2 => _Failure("Zulip TLS certificate verification failed.")
      | -3 => _Failure("Check the Zulip certificate bundle.")
      | -4 => _Failure("Cannot initialize the HTTPS client.")
      else status end
    (result, response)

  fun _pointer(value: (String | None)): Pointer[U8] tag =>
    match value
    | let s: String => s.cstring()
    else Pointer[U8]
    end

  fun @_changed(progress: _BindingProgress ref): I32 =>
    if progress.changed() then 1 else 0 end

  fun @_write(data: Pointer[U8], size: USize, count: USize, body: String ref):
    USize =>
    let len = size * count
    body.append(String.copy_cpointer(data, len))
    len

class _BindingProgress
  let _selected: _BindingSelection
  let _scratch: Array[U8] = _BindingBuffer()

  new create(selected: _BindingSelection) => _selected = selected

  fun ref changed(): Bool => _selected.changed(_scratch)

primitive _Output
  fun notice(line: String) => @zml_write_line(0, line.cstring())
  fun status(line: String) => @zml_write_line(1, line.cstring())
