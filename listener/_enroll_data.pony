use "collections"
use "crypto"
use "encode/base64"
use "json"

class val _EnrollRoute
  let host: String
  let host_key: String
  let environment: String
  let site: String

  new val create(obj: JSONObject, configured: Bool) ? =>
    host = obj("host")? as String
    host_key = _EnrollText.key(obj("host_key")? as String)?
    environment = obj("environment")? as String
    if not _EnrollText.dns(host) then error end
    if (environment != "wsl") and not _EnrollText.hex(environment, 64) then
      error
    end
    site =
      if configured then
        let value = obj("site")? as String
        _EnrollText.domain(value)?
        if obj.contains("enrollment_key") then
          _EnrollText.key(obj("enrollment_key")? as String)?
        end
        value
      else "" end

primitive _EnrollText
  fun hex(s: String, size: USize): Bool =>
    if s.size() != size then return false end
    for c in s.values() do
      if not (((c >= '0') and (c <= '9')) or ((c >= 'a') and (c <= 'f'))) then
        return false
      end
    end
    true

  fun alnum(c: U8): Bool =>
    ((c >= 'A') and (c <= 'Z')) or ((c >= 'a') and (c <= 'z')) or
      ((c >= '0') and (c <= '9'))

  fun display_name(name: String): Bool =>
    if (name.size() > 56) or not (try alnum(name(0)?) else false end) then
      return false
    end
    for c in name.values() do
      if not (alnum(c) or (c == ' ') or (c == '.') or (c == '_') or
        (c == '-'))
      then return false end
    end
    true

  fun dns(host: String): Bool =>
    if (host.size() == 0) or (host.size() > 253) then return false end
    for label in host.split(".").values() do
      if (label.size() == 0) or (label.size() > 63) or label.at("-") or
        label.at("-", -1)
      then return false end
      for c in label.values() do
        if not (alnum(c) or (c == '-')) then return false end
      end
    end
    true

  fun domain(site: String): String ? =>
    let host = site.trim(8)
    if not site.at("https://") or not dns(host) or (host != host.lower()) then
      error
    end
    host

  fun key(line: String, comment: Bool = false): String ? =>
    let fields = Array[String]
    for word in line.split().values() do
      if word.size() > 0 then
        fields.push(word)
        if comment and (fields.size() == 2) then break end
      end
    end
    if fields.size() != 2 then error end
    let encoded = fields(1)?
    if (fields(0)? != "ssh-ed25519") or (encoded.size() != 68) then error end
    let bytes: String = Base64.decode[String iso](encoded)?
    if (bytes.size() != 51) or
      not bytes.at("\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20") or
      (Base64.encode(bytes) != encoded)
    then error end
    "ssh-ed25519 " + encoded

  fun email(value: String, host: String): Bool =>
    value.at("agent-") and hex(value.trim(6, 46), 40) and
      (value.trim(46) == ("-bot@" + host))

  fun api_key(value: String): Bool =>
    if value.size() != 32 then return false end
    for c in value.values() do if not alnum(c) then return false end end
    true

  fun digest(value: String): String ? => ToHexString(SHA256(value)?)

  fun json(text: String): JSONObject ? => JSONParser.parse(text) as JSONObject
