import ctypes
import hashlib
import logging
import logging.handlers
import os
import sys
import time
from contextlib import contextmanager

from .splash import Splash


@contextmanager
def single_instance(root):
    name = "StudyPage-" + hashlib.sha256(os.fsencode(str(root).lower())).hexdigest()[:20]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user = ctypes.windll.user32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if ctypes.get_last_error() == 183:
            found = []
            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def lookup(hwnd, _):
                if user.GetPropW(ctypes.c_void_p(hwnd), name):
                    found.append(hwnd)
                    return False
                return True
            for _ in range(100):
                user.EnumWindows(lookup, 0)
                if found:
                    hwnd = ctypes.c_void_p(found[0])
                    if user.IsIconic(hwnd):
                        user.ShowWindow(hwnd, 9)
                    user.SetForegroundWindow(hwnd)
                    break
                time.sleep(.1)
            yield None
        else:
            yield name
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def run(root):
    with single_instance(root) as name:
        if not name:
            return
        logs = root / ".cache/logs"
        logs.mkdir(exist_ok=True, parents=True)
        logging.basicConfig(level=logging.INFO, handlers=[logging.handlers.RotatingFileHandler(
            logs / "desktop.log", maxBytes=2097152, backupCount=2, encoding="utf-8")])
        if sys.stderr is None:
            sys.stdout = sys.stderr = open(os.devnull, "w")
        splash = Splash()
        splash.start()
        try:
            from .server import DesktopServer
            from .window import show
            splash.update(22, "正在加载课程库")
            from backend.app import app

            server = DesktopServer(app)
            try:
                splash.update(40, "正在启动本地服务")
                server.start()
                splash.update(58, "正在创建窗口")
                show(root, server, name, splash)
            finally:
                server.stop()
        except Exception:
            logging.exception("Desktop startup failed")
            raise
        finally:
            splash.close()
