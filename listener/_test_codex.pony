use "pony_test"
use "collections"

class \nodoc\ iso _CodexUpgradeContract is UnitTest
  fun name(): String => "codex/websocket-upgrade"

  fun apply(h: TestHelper) ? =>
    let upgrade = _CodexUpgrade.create()?
    let request: String =
      String.from_array(upgrade.request("127.0.0.1:1234", "private_token")?)
    let auth = "\r\nAuthorization: Bearer private_token\r\n"
    h.assert_true(request.contains(auth))
    try
      upgrade.request("127.0.0.1:1234", "unsafe\r\nX: injected")?
      h.fail("Accepted an invalid bearer token")
    end
    let response: String = "HTTP/1.1 101 Switching Protocols\r\n" +
      "upgrade: WebSocket\r\nConnection: keep-alive, Upgrade\r\n" +
      "Sec-WebSocket-Accept: " + upgrade.accept + "\r\n"
    h.assert_true(upgrade.validate(response))
    h.assert_false(_CodexUpgrade.create()?.validate(response))
    let extended: String = response + "Sec-WebSocket-Extensions: deflate\r\n"
    h.assert_false(upgrade.validate(extended))

class _FrameLog is _CodexFrameSink
  var bytes: USize = 0
  var messages: USize = 0
  var pings: USize = 0

  fun ref text_chunk(data: Array[U8] val, last: Bool) =>
    bytes = bytes + data.size()
    if last then messages = messages + 1 end

  fun ref control(op: U8, data: Array[U8] val) ? =>
    if (op != 9) or (data.size() != 1) or (data(0)? != 'p') then error end
    pings = pings + 1

class \nodoc\ iso _CodexFragmentContract is UnitTest
  fun name(): String => "codex/chunked-wire-frames"

  fun apply(h: TestHelper) ? =>
    let decoder: _CodexFrames ref = _CodexFrames
    let sink: _FrameLog ref = _FrameLog
    decoder.feed(recover val [as U8: 1; 127; 0; 0] end, sink)?
    decoder.feed(recover val [as U8: 0; 0; 0; 1; 0; 0] end, sink)?
    let block: Array[U8] val = recover val Array[U8].init('x', 16384) end
    decoder.feed(block, sink)?
    h.assert_eq[USize](16384, sink.bytes)
    decoder.feed(block, sink)?
    decoder.feed(block, sink)?
    decoder.feed(block, sink)?
    decoder.feed(recover val [as U8: 0x89; 1; 'p'; 0x80; 1; 'y'] end, sink)?
    h.assert_eq[USize](1, sink.pings)
    h.assert_eq[USize](1, sink.messages)
    h.assert_eq[USize](65537, sink.bytes)
    decoder.feed(recover val [as U8: 0x81; 0] end, sink)?
    h.assert_eq[USize](2, sink.messages)
    try
      decoder.feed(recover val [as U8: 0x80; 0] end, sink)?
      h.fail("Accepted a continuation outside a fragmented message")
    end

class \nodoc\ iso _CodexRoutingContract is UnitTest
  fun name(): String => "codex/streaming-routes"

  fun apply(h: TestHelper) ? =>
    let uuid = "ea790da4-fe19-48ed-bfd6-73b59688fc09"
    let doc: _CodexDocument ref = _CodexDocument
    doc.feed("{\"params\":{\"thread\":{\"preview\":\"".array())?
    let block: Array[U8] val = recover val Array[U8].init('z', 16384) end
    for i in Range[USize].till(0, 75) do doc.feed(block)? end
    for c in ("\\\"id\\\":42\\\\\",\"id\":\"" + uuid +
      "\",\"ephemeral\":false,\"threadSource\":\"user\"}}," +
      "\"method\":\"thread/started\"}").values()
    do
      doc.feed(recover val [as U8: c] end)?
    end
    h.assert_eq[String](uuid, doc.finish()?.select_thread("")? as String)
    let numeric: _CodexDocument ref = _CodexDocument
    numeric.feed("{\"unused\":0.".array())?
    numeric.feed(recover val Array[U8].init('3', 2048) end)?
    numeric.feed(",\"result\":null,\"id\":42}".array())?
    h.assert_true(numeric.finish()?.reply(42)? as Bool)
    let ack = _read("{\"result\":{\"method\":\"fake\"},\"id\":3}")?
    h.assert_true(ack.reply(3)? as Bool)
    h.assert_true(ack.reply(2)? is None)
    let rejection =
      _read("{\"error\":{\"code\":-1000000000000000000},\"id\":3}")?
    h.assert_false(rejection.reply(3)? as Bool)
    h.assert_eq[String]("-1000000000000000000", rejection.code as String)
    let minimum = _read("{\"error\":{\"code\":-9223372036854775808}}")?
    h.assert_eq[String]("-9223372036854775808", minimum.code as String)
    let overflow = _read("{\"error\":{\"code\":-9223372036854775809}}")?
    h.assert_true(overflow.code is None)
    let request = _read("{\"id\":3,\"method\":\"other\",\"result\":{}}")?
    h.assert_true(request.reply(3)? is None)
    let resumed =
      _read("{\"params\":{\"status\":{\"type\":\"active\"}," +
      "\"threadId\":\"" + uuid + "\"},\"method\":\"thread/status/changed\"}")?
    h.assert_eq[String](uuid, resumed.select_thread(uuid)? as String)
    try
      _read("{\"method\":\"thread/started\",\"params\":{\"thread\":{" +
        "\"id\":\"broken\",\"ephemeral\":false,\"threadSource\":\"user\"}}}")?
        .select_thread("")?
      h.fail("Selected an invalid thread")
    end
    for bad in
      [
        "{}{}"; "{"; "42"; "{\"id\":1,\"id\":2}"
        "{\"a\":1.e0}"; "{\"a\":00}"; "{\"params\":{},\"params\":{}}"
      ].values()
    do
      try _read(bad)?; h.fail("Accepted malformed envelope: " + bad) end
    end

  fun _read(data: String): _CodexFields ? =>
    let doc: _CodexDocument ref = _CodexDocument .> feed(data.array())?
    doc.finish()?
