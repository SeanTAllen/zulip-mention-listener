use @zml_html[I32](bytes: Pointer[U8] tag, len: USize, state: _Mention ref,
  start: Pointer[None], finish: Pointer[None])

class _Mention
  let _id: String
  var _excluded: USize = 0
  var _found: Bool = false

  new create(id: I64) => _id = id.string()

  fun ref apply(content: String): Bool ? =>
    if @zml_html(
      content.cpointer(),
      content.size(),
      this,
      addressof _Mention._start,
      addressof _Mention._end) != 0
    then error end
    _found

  fun @_start(
    state: _Mention ref,
    name: Pointer[U8],
    classes: Pointer[U8],
    id: Pointer[U8])
  =>
    let tag_name = String.copy_cstring(name)
    if _Mention._excluded_tag(tag_name) then
      state._excluded = state._excluded + 1
    elseif (state._excluded == 0) and (tag_name == "span") and
      (String.copy_cstring(id) == state._id)
    then
      let tokens = String.copy_cstring(classes).split()
      let same = {(a: String, b: String): Bool => a == b }
      if tokens.contains("user-mention", same) and
        not tokens.contains("silent", same)
      then
        state._found = true
      end
    end

  fun @_end(state: _Mention ref, name: Pointer[U8]) =>
    if (state._excluded > 0) and
      _Mention._excluded_tag(String.copy_cstring(name))
    then
      state._excluded = state._excluded - 1
    end

  fun @_excluded_tag(name: String box): Bool =>
    (name == "blockquote") or (name == "pre") or (name == "code")
