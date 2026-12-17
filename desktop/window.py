import ctypes
import time
import webbrowser
from urllib.parse import urlsplit

import webview

from .bridge import Bridge
from .preferences import placement, save


def enable_resizing(form, hwnd):
    """Keep the Windows sizing/snap styles without a second non-client title bar."""
    user = ctypes.windll.user32
    controls = ctypes.windll.comctl32
    ptr, word = ctypes.c_void_p, ctypes.c_ssize_t
    callback = ctypes.WINFUNCTYPE(word, ptr, ctypes.c_uint, word, word, word, word)
    controls.DefSubclassProc.argtypes = [ptr, ctypes.c_uint, word, word]
    controls.DefSubclassProc.restype = word

    @callback
    def frame(handle, message, wparam, lparam, subclass, data):
        if message == 0x0083:  # WM_NCCALCSIZE: client content covers the frame
            return 0
        return controls.DefSubclassProc(handle, message, wparam, lparam)

    if not controls.SetWindowSubclass(hwnd, frame, 1, 0):
        raise ctypes.WinError()
    form._frame_callback = frame
    style = user.GetWindowLongW(hwnd, -16)
    user.SetWindowLongW(hwnd, -16, style | 0x00040000 | 0x00030000 | 0x00080000)
    user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0037)


def show(root, server, instance, splash=None):
    prefs = root / "data/desktop/window.json"
    storage = root / "data/desktop/webview"
    storage.mkdir(parents=True, exist_ok=True)
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window("StudyPage", server.url, frameless=True, hidden=True,
        easy_drag=False, text_select=True, min_size=(560, 420), background_color="#eef5f6")
    bridge = Bridge(window, server)
    startup_error = None
    window.expose(bridge.control)
    window.events.closing += bridge._closing
    # PyWebView dispatches loaded handlers on a worker thread after navigation.
    if server.app.state.warmup:
        window.events.loaded += server.app.state.warmup

    def setup():
        from System.Drawing import Rectangle
        from System.Windows.Forms import Screen, FormWindowState as State, FormStartPosition, Timer
        form = window.native
        user = ctypes.windll.user32
        hwnd = ctypes.c_void_p(form.Handle.ToInt64())
        enable_resizing(form, hwnd)
        screens = sorted(Screen.AllScreens, key=lambda screen: not screen.Primary)
        areas = [(a.X, a.Y, a.Width, a.Height) for a in (s.WorkingArea for s in screens)]
        x, y, w, h, maximized = placement(prefs, areas)
        form.StartPosition = FormStartPosition.Manual
        form.Bounds = Rectangle(x, y, w, h)
        form.MaximizedBounds = Screen.FromControl(form).WorkingArea
        if maximized:
            form.WindowState = State.Maximized

        if splash:
            splash.update(72, "正在加载阅读界面")
        deadline = time.monotonic() + 30
        timer = Timer()
        timer.Interval = 30

        def reveal(sender, args):
            nonlocal startup_error
            if time.monotonic() < deadline:
                if not bridge.ready.is_set():
                    return
                if splash and not splash.finished():
                    splash.update(100, "准备就绪")
                    return
            timer.Stop()
            timer.Dispose()
            if not bridge.ready.is_set():
                startup_error = "首页未能加载，请检查 WebView2 和桌面日志。"
                bridge._accepted = True
                form.Close()
                return
            user.SetPropW(hwnd, instance, 1)
            form.Show()
            form.Activate()

        timer.Tick += reveal
        timer.Start()

        def changed(sender, args):
            nonlocal maximized
            if form.WindowState == State.Normal:
                form.MaximizedBounds = Screen.FromControl(form).WorkingArea
            if form.WindowState != State.Minimized:
                maximized = form.WindowState == State.Maximized
                if form.webview.CoreWebView2:
                    form.webview.CoreWebView2.ExecuteScriptAsync(
                        "document.body?.classList.toggle('maximized'," + str(maximized).lower() + ")")

        def closing(sender, args):
            if not args.Cancel:
                bounds = form.Bounds if form.WindowState == State.Normal else form.RestoreBounds
                save(prefs, bounds, maximized)

        def navigation(sender, args):
            uri = str(args.Uri)
            if uri.split("#", 1)[0] == server.url + "/":
                return
            # A download is a navigation in some versions of WebView2.
            if uri.startswith(server.url + "/api/agent/plugins/") and uri.endswith("/export"):
                return
            args.Cancel = True
            if args.IsUserInitiated and urlsplit(uri).scheme in ("http", "https"):
                webbrowser.open(uri)

        def popup(sender, args):
            args.Handled = True
            if args.IsUserInitiated and urlsplit(str(args.Uri)).scheme in ("http", "https"):
                webbrowser.open(str(args.Uri))

        def ready(sender, args):
            if args.IsSuccess:
                if splash:
                    splash.update(86, "正在加载首页")
                core = sender.CoreWebView2
                core.NewWindowRequested -= form.browser.on_new_window_request
                core.NewWindowRequested += popup
                core.Settings.IsStatusBarEnabled = False

        form.webview.NavigationStarting += navigation
        form.webview.CoreWebView2InitializationCompleted += ready
        form.webview.NavigationCompleted += changed
        form.Resize += changed
        form.Move += changed
        form.FormClosing += closing

    window.events.before_show += setup
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(storage))
    if startup_error:
        raise RuntimeError(startup_error)
