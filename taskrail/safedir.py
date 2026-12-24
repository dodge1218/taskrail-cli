"""Create, move and delete files of a project whose folders another program may change at the same moment.

A path that was checked can lead elsewhere when it is used: a folder in it can be replaced by a link in between. So the folders from the top
down are opened one by one, never through a link, and held during the operation. POSIX: the operation is relative to the open folder. Windows
has no such calls for names; there an open folder can be neither renamed nor deleted, and a folder with something in it cannot become a link."""
from __future__ import annotations

import contextlib, os, stat, uuid
from pathlib import Path

NT = os.name == "nt"
_BY_FOLDER = {os.open, os.mkdir, os.stat, os.link, os.rename, os.unlink} <= os.supports_dir_fd


class Spot(os.PathLike):
    """A path below a folder that is trusted as it is. Only the part below is opened step by step."""
    def __init__(self, top, rel: str):
        self.top, self.rel = Path(top), os.path.normpath(rel).replace("\\", "/") if NT else os.path.normpath(rel)
        if self.rel.split("/")[0] in ("", ".", "..") or os.path.isabs(rel) or os.path.splitdrive(rel)[0]:
            raise FileExistsError(f"{rel} is not a path inside the folder")

    def __fspath__(self) -> str:
        return str(self.top / self.rel)

    name = property(lambda self: self.rel.rsplit("/", 1)[-1])
    parent = property(lambda self: Path(self).parent)


def _linked(rel: str) -> FileExistsError:
    return FileExistsError(f"{rel} or a folder above it was replaced by a link")


class Held:
    """The open folder of one spot. Every operation takes a plain name in it."""
    def __init__(self, path: Path, fd: int | None):
        self.path, self.fd = path, fd

    def at(self, name: str) -> str:
        return name if self.fd is not None else str(self.path / name)

    def stat(self, name: str) -> os.stat_result | None:
        """Of the name itself, not of what a link leads to. None: nothing there."""
        try:
            return os.stat(self.at(name), dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    def unlink(self, name: str) -> None:
        os.unlink(self.at(name), dir_fd=self.fd)

    def write(self, name: str, data: bytes) -> None:
        """Replace the file in one step."""
        tmp = f".{name}.{uuid.uuid4().hex[:8]}.tmp"
        fd = os.open(self.at(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0), 0o666, dir_fd=self.fd)
        try:
            with open(fd, "wb") as f:
                f.write(data)
            os.replace(self.at(tmp), self.at(name), src_dir_fd=self.fd, dst_dir_fd=self.fd)
        except BaseException:
            with contextlib.suppress(OSError):
                self.unlink(tmp)
            raise


def move(a: Held, src: str, b: Held, dst: str) -> None:
    """Move without replacing anything."""
    st = a.stat(src)
    if not NT and st and stat.S_ISREG(st.st_mode):
        os.link(a.at(src), b.at(dst), src_dir_fd=a.fd, dst_dir_fd=b.fd, follow_symlinks=False)  # fails when something is there; rename would replace it
        a.unlink(src)
    else:
        if b.stat(dst):
            raise FileExistsError(f"{dst} exists")
        os.rename(a.at(src), b.at(dst), src_dir_fd=a.fd, dst_dir_fd=b.fd)


@contextlib.contextmanager
def hold(spot: Spot, make: bool = False):
    """The folder the spot is in, open. `make`: create the missing folders on the way."""
    with contextlib.ExitStack() as stack:
        yield (_hold_nt if NT else _hold_posix)(spot, make, stack)


def _hold_posix(spot: Spot, make: bool, stack: contextlib.ExitStack) -> Held:
    if not _BY_FOLDER:
        raise OSError("this system cannot hold a folder open while files in it are moved")
    flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_CLOEXEC
    fd = os.open(spot.top, flags)
    stack.callback(os.close, fd)
    for part in spot.rel.split("/")[:-1]:
        if make:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, dir_fd=fd)
        try:
            fd = os.open(part, flags | os.O_NOFOLLOW, dir_fd=fd)
        except FileNotFoundError:
            raise
        except OSError as exc:
            link = False
            with contextlib.suppress(OSError):
                link = stat.S_ISLNK(os.stat(part, dir_fd=fd, follow_symlinks=False).st_mode)
            if link:
                raise _linked(spot.rel) from exc
            raise
        stack.callback(os.close, fd)
    return Held(Path(spot).parent, fd)


def _hold_nt(spot: Spot, make: bool, stack: contextlib.ExitStack) -> Held:
    path = spot.top
    held = handle = _open_nt(path, stack, link=True)
    want = _final_nt(handle)
    for part in spot.rel.split("/")[:-1]:
        up, path = path, path / part
        try:
            handle = _open_nt(path, stack)
        except FileNotFoundError:
            if not make:
                raise
            if up != spot.top:
                _fill_nt(up, stack)
                _sure_nt(held, want, spot.rel)
            with contextlib.suppress(FileExistsError):
                os.mkdir(path)
            handle = _open_nt(path, stack)
        held, want = handle, os.path.join(want, part)
        _sure_nt(held, want, spot.rel)
    if path != spot.top:
        _fill_nt(path, stack)
        _sure_nt(held, want, spot.rel)
    return Held(path, None)


def _kernel():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes, k.CreateFileW.restype = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE], w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.GetFinalPathNameByHandleW.argtypes, k.GetFinalPathNameByHandleW.restype = [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD], w.DWORD
    k.GetFileInformationByHandleEx.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    return ctypes, k


def _create_nt(path, access: int, how: int, flags: int, stack: contextlib.ExitStack) -> int:
    """Open without sharing deletion: until it is closed nobody renames or deletes it, nor a folder above it."""
    ctypes, k = _kernel()
    handle = k.CreateFileW(str(path), access, 0x1 | 0x2, None, how, flags, None)  # others may read and write
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    stack.callback(k.CloseHandle, handle)
    return handle


def _open_nt(path, stack: contextlib.ExitStack, link: bool = False) -> int:
    # FILE_LIST_DIRECTORY: a handle for attributes only would not take part in the sharing rules
    return _create_nt(path, 0x1 | 0x80, 3, 0x02000000 | (0 if link else 0x00200000), stack)


def _fill_nt(path, stack: contextlib.ExitStack) -> None:
    """An empty folder can be turned into a junction where it is. This file, deleted when it is closed, keeps it from being empty."""
    _create_nt(Path(path) / f".{uuid.uuid4().hex[:12]}.taskrail-hold", 0x40000000 | 0x00010000, 1, 0x04000000 | 0x00200000 | 0x2 | 0x100, stack)


def _final_nt(handle: int) -> str:
    ctypes, k = _kernel()
    buf = ctypes.create_unicode_buffer(32768)
    if not 0 < k.GetFinalPathNameByHandleW(handle, buf, len(buf), 0) < len(buf):
        raise ctypes.WinError(ctypes.get_last_error())
    return buf.value


def _sure_nt(handle: int, want: str, rel: str) -> None:
    """The open folder is where its path says, and is a folder and no link."""
    ctypes, k = _kernel()
    info = (ctypes.c_uint32 * 2)()  # FILE_ATTRIBUTE_TAG_INFO
    if not k.GetFileInformationByHandleEx(handle, 9, info, ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not info[0] & 0x10:
        raise NotADirectoryError(f"a folder above {rel} is a file")
    if info[0] & 0x400 and info[1] in (0xA0000003, 0xA000000C) or os.path.normcase(_final_nt(handle)) != os.path.normcase(want):
        raise _linked(rel)
