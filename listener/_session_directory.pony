use "files"

use @_mkdir[I32](path: Pointer[U8] tag) if windows
use @pony_os_eexist[I32]() if windows

primitive _SessionDirectory
  fun apply(auth: FileAuth, directory: String): Bool =>
    let path = FilePath(auth, directory)
    ifdef windows then
      // A bare drive letter names its current directory, not a directory to
      // create. UNC paths likewise start at an existing share.
      let name = path.path
      var start = Path.volume(name).size()
      try
        while start < name.size() do
          if Path.is_sep(name(start)?) then
            start = start + 1
            continue
          end
          let stop =
            try name.find(Path.sep(), start.isize())?.usize()
            else name.size() end
          if (@_mkdir(name.trim(0, stop).cstring()) != 0) and
            (@pony_os_errno() != @pony_os_eexist())
          then
            return false
          end
          start = stop
        end
        FileInfo(path)?.directory
      else false end
    else
      path.mkdir()
    end
