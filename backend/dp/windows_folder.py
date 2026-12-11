"""Windows-only, handle-verified, read-only access to user-picked course folders."""
from contextlib import ExitStack, contextmanager
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import subprocess
import sys
from threading import Lock

from backend.domain.models import StudyError, SUPPORTED_EXTENSIONS

ATTR_BLOCK = 0x2 | 0x4 | 0x400           # hidden, system, reparse point
DIRECTORY = 0x10
MAX_FILES = 400
MAX_ENTRIES = 4000


class FileInfo(C.Structure):
    _fields_ = [(name, W.DWORD if name not in {"created", "accessed", "written"} else W.FILETIME)
                for name in ("attrs", "created", "accessed", "written", "volume", "high_size",
                             "low_size", "links", "high_index", "low_index")]

    @property
    def size(self):
        return (self.high_size << 32) | self.low_size

    @property
    def identity(self):
        return f"{self.volume}:{self.high_index}:{self.low_index}:{self.created.dwHighDateTime}:{self.created.dwLowDateTime}"

    @property
    def stamp(self):
        return (self.identity, self.size, self.written.dwHighDateTime, self.written.dwLowDateTime)


def allowed_name(name):
    lowered = name.casefold()
    return bool(name and not name.startswith((".", "~")) and not name.endswith((" ", ".")) and
                not any(char in name for char in '\\/:*?"<>|\x00') and not PureWindowsPath(name).is_reserved() and
                not any(key in lowered for key in ("credential", "password", "secret", "apikey", "api_key", "api-key", "private_key")) and
                lowered not in {"node_modules", "__pycache__", "venv", "site-packages", "appdata", "windows", "system volume information"})


class WindowsFolderAccess:
    def __init__(self, protected=()):
        self.protected = tuple(Path(p).resolve() for p in protected)
        self.picker_lock = Lock()

    def select(self):
        if sys.platform != "win32":
            raise StudyError("文件夹课程当前仅支持 Windows。", 501)
        if not self.picker_lock.acquire(blocking=False):
            raise StudyError("目录选择器已打开。", 409)
        try:
            # Tk runs on the main thread of a child process, never on the ASGI loop.
            proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-m', 'backend.dp.windows_folder'],
                                  capture_output=True, encoding="utf-8", timeout=180, check=True)
            return proc.stdout.rstrip("\r\n") or None
        except (subprocess.SubprocessError, OSError):
            raise StudyError("无法打开系统目录选择器，或选择操作已超时。", 503) from None
        finally:
            self.picker_lock.release()

    @staticmethod
    def _api():
        if sys.platform != "win32":
            raise StudyError("文件夹课程当前仅支持 Windows。", 501)
        return KERNEL

    @staticmethod
    def _info(handle):
        info = FileInfo()
        if not KERNEL.GetFileInformationByHandle(handle, C.byref(info)):
            raise C.WinError(C.get_last_error())
        return info

    @contextmanager
    def _open(self, path, directory=False):
        kernel = self._api()
        # Disallow concurrent writes or rename/delete for the leaf during reads. Directories
        # share writes with normal desktop software, but cannot be replaced while held.
        handle = kernel.CreateFileW(str(path), 0x80 if directory else 0x80000000,
                                    3 if directory else 1, None, 3, 0x02000000 | 0x00200000, None)
        if handle == C.c_void_p(-1).value:
            raise C.WinError(C.get_last_error())
        try:
            info = self._info(handle)
            if info.attrs & ATTR_BLOCK or bool(info.attrs & DIRECTORY) != directory:
                raise StudyError("不读取隐藏、系统或链接路径。", 403)
            if not directory and info.links != 1:
                raise StudyError("不读取具有多个硬链接的文件。", 403)
            buffer = C.create_unicode_buffer(32768)
            count = kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
            if not 0 < count < len(buffer) or not buffer.value.startswith("\\\\?\\"):
                raise StudyError("无法确认文件实际位置。", 403)
            actual = buffer.value[4:]
            expected = str(PureWindowsPath(path))
            if actual.casefold() != expected.casefold():
                raise StudyError("实际打开的位置与已授权路径不一致。", 403)
            yield handle, info
        finally:
            kernel.CloseHandle(handle)

    def _path(self, value):
        path = Path(value)
        if (not path.is_absolute() or len(path.drive) != 2 or path.drive[1] != ':' or not path.drive[0].isascii() or not path.drive[0].isalpha() or
                ".." in path.parts or self._api().GetDriveTypeW(path.anchor) not in {2, 3, 5}):
            raise StudyError("仅支持本机磁盘上的普通课程目录。", 403)
        return path

    def _root(self, path, stack, expected=None):
        path = self._path(path)
        if path == path.parent or any(path == p or p in path.parents or path in p.parents for p in self.protected):
            raise StudyError("不能选择磁盘根目录、应用数据目录或其上级目录。", 403)
        if any(not allowed_name(part) for part in path.parts[1:]):
            raise StudyError("不能选择隐藏、系统或敏感目录。", 403)
        for parent in reversed(path.parents):
            # The volume root may itself have system attributes; it isn't user-selectable.
            if parent != parent.parent:
                stack.enter_context(self._open(parent, directory=True))
        _, info = stack.enter_context(self._open(path, directory=True))
        if expected is not None and info.identity != expected:
            raise StudyError("课程目录已移动、替换或离线，请重新绑定。", 409)
        return path, info.identity

    def root_identity(self, root):
        with ExitStack() as stack:
            return self._root(root, stack)[1]

    def scan(self, root, identity):
        files, skipped = {}, 0
        with ExitStack() as stack:
            path, _ = self._root(root, stack, identity)
            def walk(directory, prefix="", depth=0):
                nonlocal skipped
                with os.scandir(directory) as items:
                    for item in items:
                        if len(files) + skipped >= MAX_ENTRIES or len(files) >= MAX_FILES:
                            raise StudyError("目录过大，请选择更具体的课程子目录。")
                        if not allowed_name(item.name):
                            skipped += 1
                            continue
                        rel = prefix + item.name
                        try:
                            attrs = item.stat(follow_symlinks=False).st_file_attributes
                        except OSError:
                            # We cannot distinguish an inaccessible subtree from a missing
                            # one, so do not offer a partial directory diff for confirmation.
                            raise StudyError(f"无法检查「{rel}」，请检查权限后重新扫描。", 409) from None
                        if attrs & ATTR_BLOCK:
                            skipped += 1
                            continue
                        if attrs & DIRECTORY:
                            skipped += 1
                            if depth >= 12:
                                raise StudyError("目录嵌套过深，请选择更具体的课程子目录。")
                            try:
                                with self._open(directory / item.name, directory=True):
                                    walk(directory / item.name, rel + "/", depth + 1)
                            except OSError:
                                raise StudyError(f"无法完整扫描「{rel}」，请检查目录权限后重试。", 409) from None
                        elif Path(item.name).suffix.lower() in SUPPORTED_EXTENSIONS:
                            try:
                                with self._open(directory / item.name) as (_, info):
                                    files[rel] = info.stamp
                            except (OSError, StudyError):
                                files[rel] = None
                        else:
                            skipped += 1
            walk(path)
        return files

    def read(self, root, identity, relative, limit, expected=None):
        rel = PurePosixPath(relative)
        if (rel.is_absolute() or not rel.parts or rel.as_posix() != relative or
                not all(allowed_name(part) for part in rel.parts) or rel.suffix.lower() not in SUPPORTED_EXTENSIONS):
            raise StudyError("文件不属于已授权的资料范围。", 403)
        with ExitStack() as stack:
            directory, _ = self._root(root, stack, identity)
            for part in rel.parts[:-1]:
                directory /= part
                stack.enter_context(self._open(directory, directory=True))
            handle, info = stack.enter_context(self._open(directory / rel.name))
            if expected is not None and info.stamp != expected:
                raise StudyError("文件在预览后已变化，请重新同步。", 409)
            if not 0 < info.size <= limit:
                raise StudyError("文件为空或超过单文件大小限制。", 413)
            output = bytearray()
            buffer = C.create_string_buffer(min(info.size, 1024 * 1024))
            while len(output) < info.size:
                count = W.DWORD()
                if not KERNEL.ReadFile(handle, buffer, min(len(buffer), info.size - len(output)), C.byref(count), None):
                    raise C.WinError(C.get_last_error())
                if not count.value:
                    break
                output.extend(buffer.raw[:count.value])
            if len(output) != info.size or self._info(handle).stamp != info.stamp:
                raise StudyError("读取期间文件已变化，请重新同步。", 409)
            return bytes(output)


if sys.platform == "win32":
    KERNEL = C.WinDLL("kernel32", use_last_error=True)
    for name, args, result in [
        ("CreateFileW", [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE], W.HANDLE),
        ("GetFileInformationByHandle", [W.HANDLE, C.POINTER(FileInfo)], W.BOOL),
        ("GetFinalPathNameByHandleW", [W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD], W.DWORD),
        ("CloseHandle", [W.HANDLE], W.BOOL),
        ("GetDriveTypeW", [W.LPCWSTR], W.UINT),
        ("ReadFile", [W.HANDLE, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p], W.BOOL),
    ]:
        function = getattr(KERNEL, name)
        function.argtypes, function.restype = args, result


if __name__ == "__main__":
    import tkinter as tk
    from tkinter import filedialog
    dialog = tk.Tk()
    dialog.withdraw()
    dialog.attributes("-topmost", True)
    try:
        print(filedialog.askdirectory(parent=dialog, mustexist=True, title="选择 StudyPage 课程文件夹"))
    finally:
        dialog.destroy()
