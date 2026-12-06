use "crypto"
use "files"

use @zml_enroll_dir[I32](path: Pointer[U8] tag, parent: Pointer[U8] tag)
use @zml_enroll_ancestry[I32](path: Pointer[U8] tag) if posix
use @zml_enroll_new_dir[I32](path: Pointer[U8] tag)
use @zml_enroll_remove_dir[None](path: Pointer[U8] tag)
use @zml_enroll_lock[I32](path: Pointer[U8] tag)
use @zml_enroll_stat[I32](path: Pointer[U8] tag, secret: I32)
use @zml_enroll_replace[I32](src: Pointer[U8] tag, dst: Pointer[U8] tag,
  parent: Pointer[U8] tag)
use @zml_enroll_write[I32](path: Pointer[U8] tag, data: Pointer[U8] tag,
  size: USize)

class _EnrollStore
  let root: String
  let auth: FileAuth
  var _lock: I32 = -1

  new create(env: Env) ? =>
    auth = FileAuth(env.root)
    let home =
      ifdef windows then _AgyCommand._home_dir(env)
      else
        let fallback: String =
          recover val String.copy_cstring(@zml_default_home()) end
        Listener._var(env, "HOME", fallback)
      end
    if home.size() == 0 then error end
    let house =
      ifdef posix then Path.canonical(home)?
      else home end
    let config = Path.join(house, ".config")
    ifdef posix then @umask(0x3f) end
    let parent: String =
      ifdef posix then
        if @zml_enroll_ancestry(house.cstring()) == 0 then error end
        let info = try FileInfo(FilePath(auth, config))? end
        match info
        | let fi: FileInfo if fi.symlink =>
          let resolved = Path.canonical(config)?
          if @zml_enroll_ancestry(resolved.cstring()) == 0 then error end
          resolved
        else config end
      else config end
    root = Path.join(parent, "pony-zulip")
    dir(parent)?
    dir(root)?

  fun state(path: String, secret: Bool = false): I32 ? =>
    let result = @zml_enroll_stat(path.cstring(), if secret then 1 else 0 end)
    if result < 0 then error end
    result

  fun file(path: String, secret: Bool = false): Bool ? =>
    match state(path, secret)?
    | 0 => false
    | 1 => true
    else error end

  fun dir(path: String) ? =>
    let parent = Path.dir(path)
    if @zml_enroll_dir(path.cstring(), parent.cstring()) == 0 then error end

  fun ref lock(path: String) ? =>
    _lock = @zml_enroll_lock(path.cstring())
    if _lock < 0 then error end

  fun ref unlock() =>
    if _lock >= 0 then
      ifdef windows then @_close(_lock) elseif posix then @close(_lock) end
      _lock = -1
    end

  fun read(path: String): String ? =>
    if not file(path)? then error end
    with f = File.open(FilePath(auth, path)) do
      if f.errno() isnt FileOK then error end
      let size = f.size()
      if size >= (1024 * 1024) then error end
      let contents: String = String.from_array(f.read(size + 1))
      if (f.errno() isnt FileOK) and (f.errno() isnt FileEOF) then error end
      if contents.size() != size then error end
      contents
    end

  fun scratch(parent: String): String ? =>
    Path.join(parent, ".enroll-" + ToHexString(RandBytes(16)?))

  fun scratch_dir(): String ? =>
    let path = scratch(root)?
    if @zml_enroll_new_dir(path.cstring()) == 0 then error end
    path

  fun replace(from: String, to: String) ? =>
    let parent = Path.dir(to)
    if @zml_enroll_replace(from.cstring(), to.cstring(), parent.cstring()) == 0
    then error end

  fun save(path: String, value: String) ? =>
    let temp = scratch(Path.dir(path))?
    if @zml_enroll_write(temp.cstring(), value.cstring(), value.size()) == 0
    then error end
    try replace(temp, path)?
    else
      FilePath(auth, temp).remove()
      error
    end
