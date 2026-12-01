class _Backoff
  var _seconds: F64 = 1
  var gap_reported: Bool = false

  fun first(): Bool => _seconds == 1

  fun ref retry(minimum: F64 = 0): F64 =>
    let wait = _seconds.max(minimum)
    _seconds = (_seconds * 2).min(30)
    wait

  fun ref success() =>
    _seconds = 1
    gap_reported = false

  fun ref expired(): F64 =>
    if gap_reported then return retry() end
    gap_reported = true
    0
