use @zml_codex_connect[Pointer[None]](socket: Pointer[U8] tag,
  url: Pointer[U8] tag)
use @curl_easy_recv[I32](handle: Pointer[None], buffer: Pointer[U8] tag,
  capacity: USize, count: Pointer[USize])
use @curl_easy_send[I32](handle: Pointer[None], buffer: USize,
  length: USize, count: Pointer[USize])
use @curl_easy_cleanup[None](handle: Pointer[None])

class _CodexSocket
  var _handle: Pointer[None]
  var _buf: Array[U8] iso = recover Array[U8] .> undefined(16384) end

  new create(endpoint: String) ? =>
    _handle =
      ifdef windows then
        let prefix = "ws://127.0.0.1:"
        if not endpoint.at(prefix) then error end
        let port: String = endpoint.substring(prefix.size().isize())
        let number = port.u16()?
        if (number == 0) or (number.string() != port) then error end
        let url: String = "http://127.0.0.1:" + port
        @zml_codex_connect(Pointer[U8], url.cstring())
      else
        if not endpoint.at("unix:///") then error end
        let path: String = endpoint.substring(7)
        if path.contains("\x00") then error end
        @zml_codex_connect(path.cstring(), "http://localhost/".cstring())
      end
    if _handle.is_null() then error end

  fun ref read(): (Array[U8] val | None) ? =>
    var count: USize = 0
    match
      @curl_easy_recv(_handle, _buf.cpointer(), _buf.size(), addressof count)
    | 0 =>
      if count == 0 then error end
      _buf.truncate(count)
      _buf = recover Array[U8] .> undefined(16384) end
    | 81 => None // CURLE_AGAIN
    else error end

  fun ref write(data: Array[U8] val, offset: USize): USize ? =>
    var count: USize = 0
    if offset >= data.size() then error end
    match
      @curl_easy_send(
        _handle,
        data.cpointer().usize() + offset,
        data.size() - offset,
        addressof count)
    | 0 => count
    | 81 => 0
    else error end

  fun ref dispose() =>
    if not _handle.is_null() then
      @curl_easy_cleanup(_handle)
      _handle = Pointer[None]
    end

  fun _final() =>
    if not _handle.is_null() then @curl_easy_cleanup(_handle) end
