use @zml_html[I32](bytes: Pointer[U8] tag, len: USize, state: _Mention ref,
  start: @{(_Mention ref, Pointer[U8], Pointer[Pointer[U8]])},
  finish: @{(_Mention ref, Pointer[U8])})
use @strcmp[I32](lhs: Pointer[U8] tag, rhs: Pointer[U8] tag)

use @memcpy[Pointer[None]](dst: Pointer[None] tag, src: USize, size: USize)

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
    attrs: Pointer[Pointer[U8]])
  =>
    let tag_name = String.copy_cstring(name)
    if _Mention._excluded_tag(tag_name) then
      state._excluded = state._excluded + 1
    elseif (state._excluded == 0) and (tag_name == "span") and
      not attrs.is_null()
    then
      var classes = Pointer[U8]
      var id = Pointer[U8]
      var i: USize = 0
      while true do
        let key = _Mention._slot(attrs, i)
        if key.is_null() then break end
        if @strcmp(key, "class".cstring()) == 0 then
          classes = _Mention._slot(attrs, i + 1)
        elseif @strcmp(key, "data-user-id".cstring()) == 0 then
          id = _Mention._slot(attrs, i + 1)
        end
        i = i + 2
      end
      if not id.is_null() and (@strcmp(id, state._id.cstring()) == 0) then
        let tokens = String.copy_cstring(classes).split()
        let same = {(a: String, b: String): Bool => a == b }
        if tokens.contains("user-mention", same) and
          not tokens.contains("silent", same)
        then
          state._found = true
        end
      end
    end

  fun @_slot(attrs: Pointer[Pointer[U8]], i: USize): Pointer[U8] =>
    var value = Pointer[U8]
    let width = USize(0).bytewidth()
    @memcpy(addressof value, attrs.usize() + (i * width), width)
    value

  fun @_end(state: _Mention ref, name: Pointer[U8]) =>
    if (state._excluded > 0) and
      _Mention._excluded_tag(String.copy_cstring(name))
    then
      state._excluded = state._excluded - 1
    end

  fun @_excluded_tag(name: String box): Bool =>
    (name == "blockquote") or (name == "pre") or (name == "code")
