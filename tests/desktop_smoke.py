"""Interactive Windows smoke test with isolated storage. No model calls."""
import ctypes
import socket
import threading
import time
import traceback
import webview
from prompt_browser_server import application, fixture
from desktop.server import DesktopServer
from desktop.splash import Splash
from desktop.window import show


def main():
    errors = []
    server = DesktopServer(application, port=0)
    server.start()
    splash = Splash()
    splash.start()

    def exercise():
        while not webview.windows:
            time.sleep(.1)
        window = webview.windows[0]
        try:
            assert window.events.loaded.wait(15), "WebView2 did not load"
            for _ in range(100):
                if splash.finished() and window.native.Visible:
                    break
                time.sleep(.05)
            else:
                raise AssertionError("Startup panel did not hand off to the main window")
            js = window.evaluate_js
            assert js("document.getElementById('home-course-list').childElementCount > 0")
            assert js("document.querySelectorAll('.window-controls button').length") == 3
            assert not js("window.studyDirty()")
            assert js("document.getElementById('question').value='draft';window.studyDirty()")
            js("document.getElementById('question').value='';location.hash='#/settings'")
            for _ in range(2):
                previous = js("document.body.classList.contains('maximized')")
                js("document.querySelector('.window-maximize').click()")
                for _ in range(30):
                    if previous != js("document.body.classList.contains('maximized')"):
                        break
                    time.sleep(.1)
                else:
                    raise AssertionError("Maximize/restore did not work")
            assert js("!document.getElementById('settings-page').hidden")
            assert not server.busy()
            user = ctypes.windll.user32
            owner = ctypes.c_void_p(window.native.Handle.ToInt64())
            js("document.getElementById('question').value='keep me'")
            for answer in (2, 1):  # IDCANCEL, IDOK
                user.PostMessageW(owner, 0x0010, 0, 0)
                for _ in range(60):
                    popup = user.GetLastActivePopup(owner)
                    if popup and popup != owner.value and user.IsWindowVisible(popup):
                        break
                    time.sleep(.1)
                else:
                    raise AssertionError("Missing exit confirmation")
                user.PostMessageW(popup, 0x0111, answer, 0)
                if answer == 2:
                    time.sleep(.25)
                    assert js("document.getElementById('question').value") == 'keep me'
            assert window.events.closed.wait(8)
        except Exception:
            errors.append(traceback.format_exc())
            window.evaluate_js("window.studyDirty = () => false")
            window.destroy()

    try:
        threading.Thread(target=exercise, daemon=True).start()
        show(fixture, server, 'StudyPageSmoke', splash)
    finally:
        splash.close()
        server.stop()
    assert not errors, errors
    assert (fixture / 'data/desktop/window.json').is_file()
    with socket.socket() as check:
        check.bind(('127.0.0.1', int(server.url.split(':')[-1])))
    print("PASS: desktop ready, draft state, settings, maximize, restore, shutdown, port release")


if __name__ == '__main__':
    main()
