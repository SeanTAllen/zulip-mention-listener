use "buffered"
use "crypto"

class _CodexFrames
  embed _input: Reader = Reader
  var _remaining: U64 = 0
  var _opcode: U8 = 0
  var _fin: Bool = false
  var _fragmented: Bool = false
  var _header: Bool = true

  fun ref feed(chunk: Array[U8] val, sink: _CodexFrameSink) ? =>
    _input.append(chunk)
    while true do
      if _header then
        if _input.size() < 2 then return end
        let a = _input.peek_u8()?
        let b = _input.peek_u8(1)?
        if ((a and 0x70) != 0) or ((b and 0x80) != 0) then error end
        _fin = (a and 0x80) != 0
        _opcode = a and 15
        let size = b and 127
        _remaining =
          if size == 127 then
            if _input.size() < 10 then return end
            let n = _input.peek_u64_be(2)?
            if (n < 65536) or (n > I64.max_value().u64()) then error end
            _input.skip(10)?
            n
          elseif size == 126 then
            if _input.size() < 4 then return end
            let n = _input.peek_u16_be(2)?
            if n < 126 then error end
            _input.skip(4)?
            n.u64()
          else
            _input.skip(2)?
            size.u64()
          end
        match _opcode
        | 0 => if not _fragmented then error end
        | 1 => if _fragmented then error end
        | 8 | 9 | 10 =>
          if (not _fin) or (_remaining > 125) then error end
        else error end
        _header = false
      end
      if _opcode >= 8 then
        if _input.size().u64() < _remaining then return end
        let data: Array[U8] val = _input.block(_remaining.usize())?
        sink.control(_opcode, data)?
        _header = true
      else
        if (_remaining > 0) and (_input.size() == 0) then return end
        let n = _remaining.min(_input.size().u64())
        let data: Array[U8] val = _input.block(n.usize())?
        _remaining = _remaining - n
        _header = _remaining == 0
        if _header then _fragmented = not _fin end
        sink.text_chunk(data, _header and _fin)?
      end
    end

primitive _CodexFrame
  fun apply(opcode: U8, data: Array[U8] val): Array[U8] val ? =>
    let mask = RandBytes(4)?
    let len = data.size()
    let frame = recover iso Array[U8](len + 14) end
    frame.push(0x80 or opcode)
    if len < 126 then
      frame.push(0x80 or len.u8())
    else
      let width: USize = if len < 65536 then 2 else 8 end
      frame.push(if width == 2 then 0xfe else 0xff end)
      var i = width
      while i > 0 do
        i = i - 1
        frame.push((len.u64() >> (i.u64() * 8)).u8())
      end
    end
    frame.append(mask)
    for (index, byte) in data.pairs() do
      frame.push(byte xor mask(index % 4)?)
    end
    consume frame

interface _CodexFrameSink
  fun ref text_chunk(data: Array[U8] val, last: Bool) ?
  fun ref control(opcode: U8, data: Array[U8] val) ?
