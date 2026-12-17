"""Small startup panel. Only its own UI thread touches Tk widgets."""
import ctypes
import logging
import math
import threading
import time


class Splash:
    def __init__(self):
        self._stage = (8, "正在启动")
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="StudyPage splash", daemon=True)

    def start(self):
        # Use the same DPI mode as the WinForms host, before creating any windows.
        ctypes.windll.user32.SetProcessDPIAware()
        self._thread.start()

    def update(self, percent, label):
        self._stage = (percent, label)

    def close(self):
        self._stop.set()
        self._thread.join(timeout=1)

    def finished(self):
        return not self._thread.is_alive()

    def _run(self):
        try:
            import tkinter as tk

            root = tk.Tk()
            root.withdraw()
            try:
                self._draw(root)
            finally:
                root.destroy()
        except Exception:
            logging.exception("Startup panel unavailable")

    def _draw(self, root):
        import tkinter as tk
        from PIL import Image, ImageDraw, ImageTk

        scale = root.winfo_fpixels("1i") / 96
        def px(value):
            return round(value * scale)

        width, height = px(232), px(194)
        x = (root.winfo_screenwidth() - width) // 2
        y = (root.winfo_screenheight() - height) // 2
        root.title("StudyPage · 启动")
        root.overrideredirect(True)
        root.geometry(f"{width}x{height}+{x}+{y}")
        key = "#ff00ff"
        root.attributes("-transparentcolor", key)
        canvas = tk.Canvas(root, width=width, height=height, bg=key, highlightthickness=0)
        canvas.pack()
        panel = Image.new("RGB", (width, height), key)
        ImageDraw.Draw(panel).rounded_rectangle((0, 0, width-1, height-1), radius=px(18),
                                                fill="white", outline="#dce6e4")
        background = ImageTk.PhotoImage(panel, master=root)
        canvas.create_image(0, 0, anchor="nw", image=background)
        center = width // 2
        ring = canvas.create_image(center, px(70))
        value = canvas.create_text(center, px(70), font=("Segoe UI Semibold", -px(21)), fill="#305f55")
        canvas.create_text(center, px(136), text="StudyPage", font=("Segoe UI Semibold", -px(18)), fill="#303638")
        caption = canvas.create_text(center, px(162), font=("Microsoft YaHei UI", -px(12)), fill="#667773")

        # Interpolate between completed milestones without advancing beyond them.
        previous = -1
        shown = 0
        last = time.monotonic()
        while not self._stop.is_set():
            target, label = self._stage
            now = time.monotonic()
            shown += (target - shown) * (1 - math.exp(-(now - last) * 7))
            last = now
            percent = 100 if target == 100 else round(shown)
            if percent != previous:
                size = px(90)
                image = Image.new("RGB", (size * 3, size * 3), "white")
                draw = ImageDraw.Draw(image)
                bounds = (3, 3, image.width - 4, image.height - 4)
                draw.ellipse(bounds, outline="#e7f0ee", width=px(5) * 3)
                if percent:
                    draw.arc(bounds, -90, -90 + percent * 3.6, fill="#416e63", width=px(5) * 3)
                photo = ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=root)
                canvas.itemconfigure(ring, image=photo)
                canvas.itemconfigure(value, text=f"{percent}%")
                canvas.itemconfigure(caption, text=label)
                if previous < 0:
                    root.deiconify()
                    root.lift()
                previous = percent
            root.update()
            if percent == 100:
                self._stop.wait(.1)
                return
            self._stop.wait(.016)
