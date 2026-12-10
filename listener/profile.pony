use "collections"
use "encode/base64"
use "files"

use @fopen[Pointer[None]](path: Pointer[U8] tag, mode: Pointer[U8] tag)
use @fread[USize](
  data: Pointer[U8] tag, size: USize, count: USize, file: Pointer[None])
use @ferror[I32](file: Pointer[None])
use @fclose[I32](file: Pointer[None])

class val _Failure
  let message: String

  new val create(message': String) => message = message'

class val _Profile
  let site: String
  let email: String
  let key: String
  let imported_id: (I64 | None)
  let authorization: String
  let ca: (String | None)

  new val create(
    site': String,
    email': String,
    key': String,
    ca': (String | None),
    imported_id': (I64 | None) = None) ?
  =>
    site = _Origin(site')?
    email = email'
    key = key'
    authorization = "Authorization: Basic " + Base64.encode(email + ":" + key)
    ca = ca'
    imported_id = imported_id'
    if (email.size() == 0) or (key.size() == 0) then error end
    match ca
    | let path: String =>
      if path.contains(String.from_array([0])) then error end
    end

primitive _Origin
  fun apply(value: String): String ? =>
    if not value.at("https://") then error end
    let site: String =
      if value.at("/", -1) then value.substring(0, -1) else value end
    let parts = site.substring(8).split(":")
    if parts.size() > 2 then error end
    let host = parts(0)?
    if (host.size() == 0) or (host.size() > 253) then error end
    for label in host.split(".").values() do
      if (label.size() == 0) or (label.size() > 63) or
        (label(0)? == '-') or (label(label.size() - 1)? == '-')
      then error end
      for c in label.values() do
        if not (((c >= 'a') and (c <= 'z')) or ((c >= 'A') and (c <= 'Z')) or
          ((c >= '0') and (c <= '9')) or (c == '-'))
        then error end
      end
    end
    if parts.size() == 2 then
      let port = parts(1)?
      for c in port.values() do if (c < '0') or (c > '9') then error end end
      if port.u16()? == 0 then error end
    end
    site

primitive _Profiles
  fun load(auth: FileAuth, path: String): (_Profile | _Failure) =>
    let file = @fopen(path.cstring(), "rb".cstring())
    if file.is_null() then
      return _Failure("Cannot open the session's private Zulip profile.")
    end
    let contents: String =
      recover val
        let data = String
        let buffer = Array[U8].init(0, 8192)
        repeat
          let n = @fread(buffer.cpointer(), 1, buffer.size(), file)
          data.append(buffer, 0, n)
          if n < buffer.size() then break end
        until false end
        data
      end
    let ok = @ferror(file) == 0
    @fclose(file)
    if ok then try return parse(contents)? end end
    _Failure("Check the private Zulip profile and its HTTPS site.")

  fun parse(text: String): _Profile ? =>
    (let api, let defaults) = _ini(text)?
    let ca = try _field(api, defaults, "cert_bundle")? end
    _Profile(
      _field(api, defaults, "site")?,
      _field(api, defaults, "email")?,
      _field(api, defaults, "key")?,
      ca,
      _imported_id(api, defaults)?)?

  fun imported_id(text: String): (I64 | None) ? =>
    (let api, let defaults) = _ini(text)?
    _imported_id(api, defaults)?

  fun user_id(value: String): I64 ? =>
    for c in value.values() do if (c < '0') or (c > '9') then error end end
    let id = value.i64(10)?
    if id < 1 then error end
    id

  fun _imported_id(
    api: Map[String, String] box,
    defaults: Map[String, String] box)
    : (I64 | None) ?
  =>
    let field = "listener_imported_user_id"
    if api.contains(field) or defaults.contains(field) then
      user_id(_field(api, defaults, field)?)?
    end

  fun identity(text: String): (String, String) ? =>
    (let api, let defaults) = _ini(text)?
    (_field(api, defaults, "site")?, _field(api, defaults, "email")?)

  fun _ini(text: String): (Map[String, String], Map[String, String]) ? =>
    var pos: USize = 0
    while pos < text.size() do
      (let rune, let width) = text.utf32(pos.isize())?
      if (rune == 0xFFFD) and (width == 1) then error end
      pos = pos + width.usize()
    end
    let sections = Map[String, Map[String, String]]
    let defaults = Map[String, String]
    sections("DEFAULT") = defaults
    var section: (Map[String, String] | None) = None
    var key: (String | None) = None
    var indent: USize = 0
    let lines = text.clone() .> replace("\r\n", "\n") .> replace("\r", "\n")
    for raw in lines.split("\n").values() do
      let line: String = _trim(raw)?
      if line.at("#") or line.at(";") then continue end
      if line.size() == 0 then
        match (section, key)
        | (let fields: Map[String, String], let k: String) =>
          fields(k) = fields(k)? + "\n"
        end
        continue
      end
      let offset = raw.codepoints(0, raw.find(line)?)
      if offset > indent then
        match (section, key)
        | (let fields: Map[String, String], let k: String) =>
          fields(k) = fields(k)? + "\n" + line
          continue
        end
      end
      indent = offset
      if line.at("[") and line.contains("]") then
        let name: String = line.substring(1, line.rfind("]")?)
        if name == "DEFAULT" then section = defaults
        else
          if (name.size() == 0) or sections.contains(name) then error end
          let fields = Map[String, String]
          sections(name) = fields
          section = fields
        end
        key = None
      else
        let fields = section as Map[String, String]
        let equals_at = try line.find("=")? else line.size().isize() end
        let colon = try line.find(":")? else line.size().isize() end
        let sep = equals_at.min(colon)
        if (sep == 0) or (sep == line.size().isize()) then error end
        let name: String = _trim(line.substring(0, sep))?.lower()
        if fields.contains(name) then error end
        key = name
        fields(name) = _trim(line.substring(sep + 1))?
      end
    end
    (sections("api")?, defaults)

  fun _field(
    api: Map[String, String] box,
    defaults: Map[String, String] box,
    key: String)
    : String ?
  =>
    let value = try api(key)? else defaults(key)? end
    _trim(value)?

  fun _trim(s: String box): String ? =>
    var first = s.size()
    var last: USize = 0
    var pos: USize = 0
    while pos < s.size() do
      (let rune, let width) = s.utf32(pos.isize())?
      if not _space(rune) then
        first = first.min(pos)
        last = pos + width.usize()
      end
      pos = pos + width.usize()
    end
    s.substring(first.isize(), last.isize())

  fun _space(c: U32): Bool =>
    ((c >= 9) and (c <= 13)) or ((c >= 0x1C) and (c <= 0x20)) or
      (c == 0x85) or (c == 0xA0) or (c == 0x1680) or
      ((c >= 0x2000) and (c <= 0x200A)) or (c == 0x2028) or
      (c == 0x2029) or (c == 0x202F) or (c == 0x205F) or (c == 0x3000)
