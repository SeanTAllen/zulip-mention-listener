use "json"
use "collections"

class _CodexDocument
  let fields: _CodexFields
  let _parser: JSONTokenParser
  embed _string: _CodexString = _CodexString
  var _quoted: Bool = false
  embed _number: _CodexNumber = _CodexNumber

  new create() =>
    fields = _CodexFields
    _parser = JSONTokenParser(fields)

  fun ref feed(data: Array[U8] val) ? =>
    let structural = recover iso Array[U8] end
    for c in data.values() do
      if not _quoted then
        if _number.active() then
          if _number.add(c)? then continue end
          structural.append(_number.take()?)
        end
        if ((c >= '0') and (c <= '9')) or (c == '-') then
          _number.start(c)
          continue
        end
      end
      if _quoted then
        if _string.add(c)? then
          structural.append(_string.take())
          structural.push('"')
          _quoted = false
        end
      else
        structural.push(c)
        _quoted = c == '"'
      end
    end
    _parser.feed(consume structural)?

  fun ref finish(): _CodexFields ? =>
    if _number.active() then _parser.feed(_number.take()?)? end
    _parser.finish()?
    if _quoted or _parser.incomplete() or not fields.complete then error end
    fields

primitive _Negative
primitive _Zero
primitive _Integer
primitive _Point
primitive _Fraction
primitive _Exponent
primitive _ExponentSign
primitive _ExponentDigits

type _NumberPhase is
  ( None | _Negative | _Zero | _Integer | _Point | _Fraction | _Exponent
  | _ExponentSign | _ExponentDigits )

class _CodexNumber
  var _phase: _NumberPhase = None
  var _digits: Array[U8] iso = recover Array[U8] end

  fun active(): Bool => _phase isnt None

  fun ref start(c: U8) =>
    _digits.push(c)
    _phase =
      match c
      | '-' => _Negative
      | '0' => _Zero
      else _Integer end

  fun ref add(c: U8): Bool ? =>
    if (c >= '0') and (c <= '9') then
      match _phase
      | _Zero => error
      | _Negative => _phase = if c == '0' then _Zero else _Integer end
      | _Point => _phase = _Fraction
      | _Exponent | _ExponentSign => _phase = _ExponentDigits
      end
      if _digits.size() < 21 then _digits.push(c) end
    elseif c == '.' then
      if (_phase isnt _Integer) and (_phase isnt _Zero) then error end
      _phase = _Point
    elseif (c == 'e') or (c == 'E') then
      if (_phase isnt _Integer) and (_phase isnt _Zero) and
        (_phase isnt _Fraction)
      then
        error
      end
      _phase = _Exponent
    elseif (c == '+') or (c == '-') then
      if _phase isnt _Exponent then error end
      _phase = _ExponentSign
    else
      return false
    end
    true

  fun ref take(): Array[U8] val ? =>
    let phase = _phase = None
    let raw: Array[U8] val = _digits = recover Array[U8] end
    match phase
    | _Zero | _Integer =>
      let text = String.from_array(raw)
      if text == "-9223372036854775808" then return raw end
      if raw.size() <= 20 then
        try
          if text.i64()?.string() == text then return raw end
        end
      end
      "0.5".array()
    | _ExponentDigits | _Fraction => "0.5".array()
    else error end

class _CodexString
  // A routing value is at most a 36-byte ASCII UUID, or 216 bytes escaped.
  // Longer strings cannot match and project to the empty string.
  var _bytes: Array[U8] iso = recover iso Array[U8] end
  var _long: Bool = false
  var _escaped: Bool = false
  var _digits: U8 = 0
  var _unit: U16 = 0
  var _surrogate: Bool = false
  var _continuations: U8 = 0
  var _min: U8 = 0x80
  var _max: U8 = 0xbf

  fun ref add(c: U8): Bool ? =>
    if _continuations > 0 then
      if (c < _min) or (c > _max) then error end
      _continuations = _continuations - 1
      _min = 0x80
      _max = 0xbf
    elseif _digits > 0 then
      let hex = _HexDigit(c)?
      _unit = (_unit << 4) or hex.u16()
      _digits = _digits - 1
      if _digits == 0 then
        if _surrogate != ((_unit >= 0xdc00) and (_unit <= 0xdfff)) then
          error
        end
        _surrogate = (_unit >= 0xd800) and (_unit <= 0xdbff)
      end
    elseif _escaped then
      if _surrogate and (c != 'u') then error end
      match c
      | 'u' => _digits = 4; _unit = 0
      | '"' | '\\' | '/' | 'b' | 'f' | 'n' | 'r' | 't' => None
      else error end
      _escaped = false
    elseif c == '\\' then
      _escaped = true
    elseif _surrogate then
      error
    elseif c == '"' then
      return true
    elseif c < 0x20 then
      error
    elseif c >= 0x80 then
      if (c >= 0xc2) and (c <= 0xdf) then
        _continuations = 1
      elseif (c >= 0xe0) and (c <= 0xef) then
        _continuations = 2
        if c == 0xe0 then _min = 0xa0 end
        if c == 0xed then _max = 0x9f end
      elseif (c >= 0xf0) and (c <= 0xf4) then
        _continuations = 3
        if c == 0xf0 then _min = 0x90 end
        if c == 0xf4 then _max = 0x8f end
      else
        error
      end
    end
    if not _long then
      if _bytes.size() >= 216 then _bytes.clear(); _long = true
      else _bytes.push(c) end
    end
    false

  fun ref take(): Array[U8] val =>
    _long = false
    _bytes = recover iso Array[U8] end

primitive _HexDigit
  fun apply(c: U8): U8 ? =>
    if (c >= '0') and (c <= '9') then c - '0'
    elseif (c >= 'a') and (c <= 'f') then (c - 'a') + 10
    elseif (c >= 'A') and (c <= 'F') then (c - 'A') + 10
    else error end

primitive _Envelope
primitive _Params
primitive _Thread
primitive _RPCError
primitive _Status
type _CodexPath is (_Envelope | _Params | _Thread | _Status | _RPCError | None)

class _CodexFields is JSONTokenNotify
  embed _path: Array[_CodexPath] = Array[_CodexPath]
  var _key: String = ""
  var complete: Bool = false
  var has_method: Bool = false
  var has_id: Bool = false
  var id: (I64 | None) = None
  var method: String = ""
  var result: Bool = false
  var code: (String | None) = None
  var rejected: Bool = false
  var thread: String = ""
  var user_thread: (Bool | None) = None
  var ephemeral: (Bool | None) = None
  var resumed: String = ""
  var loaded: (Bool | None) = None
  embed _seen: Set[String] = Set[String]

  fun ref apply(parser: JSONTokenParser, token: JSONToken) =>
    if complete then parser.abort(); return end
    if _path.size() == 0 then
      if token is JSONTokenObjectStart then _path.push(_Envelope)
      else parser.abort() end
      return
    end
    try
      match token
      | let key: JSONTokenKey => _key = key.value; return
      | JSONTokenObjectEnd | JSONTokenArrayEnd =>
        _path.pop()?
        complete = _path.size() == 0
        return
      end
      let parent = _path(_path.size() - 1)?
      let key = _key = ""
      let str: String =
        match token
        | let s: JSONTokenString => s.value
        else "" end
      var child: _CodexPath = None
      match (parent, key)
      | (_Envelope, "id") =>
        has_id = true
        try id = (token as JSONTokenNumber).value as I64 end
      | (_Envelope, "method") =>
        has_method = true
        method = str
      | (_Envelope, "result") => result = true
      | (_Envelope, "error") => rejected = true; child = _RPCError
      | (_RPCError, "code") =>
        try code = _error_code((token as JSONTokenNumber).value) end
      | (_Envelope, "params") => child = _Params
      | (_Params, "thread") => child = _Thread
      | (_Params, "status") => child = _Status
      | (_Params, "threadId") => resumed = str
      | (_Thread, "id") => thread = str
      | (_Thread, "threadSource") =>
        match token
        | JSONTokenNull => user_thread = false
        | let name: JSONTokenString => user_thread = name.value == "user"
        end
      | (_Thread, "ephemeral") =>
        ephemeral =
          match token
          | JSONTokenTrue => true
          | JSONTokenFalse => false
          else None end
      | (_Status, "type") =>
        try
          let name = (token as JSONTokenString).value
          loaded = (name == "idle") or (name == "active")
        end
      else
        if (token is JSONTokenObjectStart) or (token is JSONTokenArrayStart)
        then
          _path.push(None)
        end
        return
      end
      let identity: String =
        if parent is _Thread then "thread." + key else key end
      if _seen.contains(identity) then parser.abort(); return end
      _seen.set(identity)
      match token
      | JSONTokenObjectStart => _path.push(child)
      | JSONTokenArrayStart => _path.push(None)
      end
    else
      parser.abort()
    end

  fun _error_code(n: (I64 | F64)): (String | None) =>
    match n
    | let integer: I64 => integer.string()
    | let value: F64 if value == I64.min_value().f64() =>
      I64.min_value().string()
    end

  fun reply(number: I64): (Bool | None) ? =>
    if has_method or (id isnt number) then return None end
    if result == rejected then error end
    result

  fun select_thread(resume_id: String): (String | None) ? =>
    if has_id then return None end
    if (resume_id == "") and (method == "thread/started") then
      if (ephemeral is true) or (user_thread is false) then
        return None
      end
      if (user_thread isnt true) or (ephemeral isnt false) then error end
      if not _ThreadUUID(thread) then error end
      thread
    elseif (resume_id != "") and (method == "thread/status/changed") then
      if not _ThreadUUID(resumed) then error end
      if resumed != resume_id then return None end
      match \exhaustive\ loaded
      | true => resume_id
      | false => None
      | None => error
      end
    end

primitive _ThreadUUID
  fun apply(s: String): Bool =>
    if s.size() != 36 then return false end
    for (i, c) in s.array().pairs() do
      match i
      | 8 | 13 | 18 | 23 => if c != '-' then return false end
      else try _HexDigit(c)? else return false end end
    end
    true
