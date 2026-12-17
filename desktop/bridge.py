"""Only fixed window controls are exposed to the page."""
import ctypes
import logging
import threading


class Bridge:
    def __init__(self, window, server):
        self._window = window
        self._server = server
        self.ready = threading.Event()
        self._checking = False
        self._accepted = False

    def control(self, action):
        if action == "ready":
            self.ready.set()
            return
        from System import Action
        form = self._window.native
        def apply():
            from System.Windows.Forms import FormWindowState as State
            if action == "maximize":
                form.WindowState = State.Normal if form.WindowState == State.Maximized else State.Maximized
            elif action == "minimize":
                form.WindowState = State.Minimized
            elif action == "close":
                form.Close()
            elif action in ("move", "w", "e", "n", "nw", "ne", "s", "sw", "se"):
                hit = {"move": 2, "w": 10, "e": 11, "n": 12, "nw": 13, "ne": 14, "s": 15, "sw": 16, "se": 17}
                user = ctypes.windll.user32
                if user.GetAsyncKeyState(1) & 0x8000:
                    user.ReleaseCapture()
                    user.SendMessageW(ctypes.c_void_p(form.Handle.ToInt64()), 0x00A1, hit[action], user.GetMessagePos())
        form.BeginInvoke(Action(apply))

    def _closing(self):
        if self._accepted:
            return True
        if not self._checking:
            self._checking = True
            # The UI thread must return to the message pump for evaluate_js.
            threading.Thread(target=self._check, daemon=True).start()
        return False

    def _check(self):
        from System import Action
        from System.Windows.Forms import MessageBox, MessageBoxButtons, DialogResult, MessageBoxIcon, MessageBoxDefaultButton
        form = self._window.native
        try:
            dirty = self._window.evaluate_js('Boolean(window.studyDirty?.())')
        except Exception:
            logging.warning("Could not check pending edits")
            dirty = True

        def confirm():
            try:
                pending = []
                if self._server.busy():
                    pending.append("有任务正在运行。退出将停止生成，并等待资料写入完成。")
                if dirty:
                    pending.append("尚未保存的编辑或草稿将丢失。")
                if pending and MessageBox.Show(form, "\n".join(pending) + "\n\n确认退出 StudyPage？",
                        "StudyPage", MessageBoxButtons.OKCancel, MessageBoxIcon.Warning,
                        MessageBoxDefaultButton.Button2) != DialogResult.OK:
                    return
                self._accepted = True
                form.Close()
            finally:
                self._checking = False
        form.BeginInvoke(Action(confirm))
