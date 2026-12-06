use "crypto"
use "encode/base64"

class val _CodexUpgrade
  let key: String
  let accept: String

  new val create() ? =>
    key = Base64.encode(RandBytes(16)?)
    let digest = Digest.sha1()?
    digest.append(key)?
    digest.append("258EAFA5-E914-47DA-95CA-C5AB0DC85B11")?
    accept = Base64.encode(digest.final()?)

  fun request(host: String, token: String): Array[U8] val ? =>
    let auth: String =
      if token.size() == 0 then ""
      else
        if token.size() > 256 then error end
        for c in token.values() do
          let valid = ((c >= '0') and (c <= '9')) or
            ((c >= 'A') and (c <= 'Z')) or ((c >= 'a') and (c <= 'z')) or
            (c == '-') or (c == '_')
          if not valid then error end
        end
        "Authorization: Bearer " + token + "\r\n"
      end
    let text: String = "GET / HTTP/1.1\r\nHost: " + host +
      "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
      "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + key + "\r\n" +
      auth + "\r\n"
    text.array()

  fun validate(header: String): Bool =>
    try
      let lines: Array[String] val = header.split_by("\r\n")
      let status = lines(0)?
      if (status != "HTTP/1.1 101") and
        not status.at("HTTP/1.1 101 ") then return false end
      var upgrade = false
      var connection = false
      var proof = false
      for (i, line) in lines.pairs() do
        if i == 0 then continue end
        if line.size() == 0 then continue end
        let colon = line.find(":")?
        let name: String = line.substring(0, colon).lower()
        let value: String = line.substring(colon + 1) .> strip(" \t")
        match name
        | "upgrade" => upgrade = value.lower() == "websocket"
        | "connection" =>
          for part in value.lower().split(",").values() do
            if (part.clone() .> strip(" \t")) == "upgrade" then
              connection = true
            end
          end
        | "sec-websocket-accept" =>
          if proof or (value != accept) then return false end
          proof = true
        | "sec-websocket-protocol" | "sec-websocket-extensions" =>
          return false
        end
      end
      upgrade and connection and proof
    else false end
