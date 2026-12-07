"""The Mac "how to get a Groq key" guide: 7 big picture slides (guide/mac/mac_step1.png ... 7).

Used on Mac and Windows (setup_window shows it when you pick "No, show me how"). The pictures show a Mac,
but the steps on console.groq.com are the same on Windows.
Controls: X closes it, the arrows (or the ← → keys) move between slides with a sideways slide,
and on the last slide the right arrow becomes "I have my key".
"""
import sys
import time
import tkinter as tk
import webbrowser
from pathlib import Path

from PIL import Image, ImageTk

SLIDES_DIR = Path(__file__).parent / "guide" / "mac"
COUNT = 7
IMG_W, IMG_H = 880, 550          # the slides are 16:10 screenshots, shown at this size
BG, FG, DIM, OFF, BLUE, BTN = "#1f1f23", "#ececec", "#9a9a9f", "#4a4a52", "#5b8def", "#34343a"
UI = "Segoe UI" if sys.platform == "win32" else "Helvetica"
SLIDE_MS = 250                   # how long one slide-over takes


class MacGuide:
    def __init__(self, parent, on_have_key, on_close=None):
        self.on_have_key, self.on_close = on_have_key, on_close
        self.win = tk.Toplevel(parent)
        self.win.title("How to get your free Groq key")
        self.win.configure(bg=BG)
        self.win.resizable(False, False)
        try:
            self.win.iconbitmap(str(Path(__file__).parent / "kairo_logo_blue.ico"))
        except tk.TclError:
            pass

        top = tk.Frame(self.win, bg=BG)
        top.pack(fill="x", padx=16, pady=(12, 8))
        self.counter = tk.Label(top, bg=BG, fg=DIM, font=(UI, 12))
        self.counter.pack(side="left")
        close = tk.Label(top, text="✕", bg=BG, fg=DIM, font=(UI, 16), cursor="hand2", padx=6)
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self.close())
        close.bind("<Enter>", lambda e: close.config(fg=FG))
        close.bind("<Leave>", lambda e: close.config(fg=DIM))

        # The slides sit side by side in a strip; only one fits in this window-sized view at a time.
        view = tk.Frame(self.win, bg=BG, width=IMG_W, height=IMG_H)
        view.pack(padx=16)
        view.pack_propagate(False)
        self.images, self.labels = [], []
        for i in range(COUNT):
            img = Image.open(SLIDES_DIR / f"mac_step{i + 1}.png").convert("RGB").resize((IMG_W, IMG_H), Image.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self.images.append(photo)          # keep a reference, or Tk throws the picture away
            label = tk.Label(view, image=photo, bg=BG, bd=0)
            self.labels.append(label)

        nav = tk.Frame(self.win, bg=BG)
        nav.pack(fill="x", padx=16, pady=12)
        self.prev_btn = self._button(nav, "◀", self.prev)
        self.prev_btn.pack(side="left")
        self.next_btn = self._button(nav, "▶", self.next)
        self.next_btn.pack(side="right")
        mid = tk.Frame(nav, bg=BG)
        mid.pack(expand=True)
        self._button(mid, "Open console.groq.com", lambda: webbrowser.open("https://console.groq.com/keys")).pack(side="left", padx=(0, 16))
        self.dots = tk.Canvas(mid, width=COUNT * 18, height=14, bg=BG, highlightthickness=0)
        self.dots.pack(side="left")

        self.win.bind("<Left>", lambda e: self.prev())
        self.win.bind("<Right>", lambda e: self.next())
        self.win.bind("<Escape>", lambda e: self.close())
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        self.index, self.pos, self.anim = 0, 0.0, None
        self.layout()
        self.update_nav()
        self.win.update_idletasks()
        x = (self.win.winfo_screenwidth() - self.win.winfo_reqwidth()) // 2
        y = (self.win.winfo_screenheight() - self.win.winfo_reqheight()) // 2
        self.win.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.win.focus_force()

    def _button(self, parent, text, command):
        b = tk.Label(parent, text=text, bg=BTN, fg=FG, font=(UI, 13), padx=14, pady=6, cursor="hand2")
        b.bind("<Button-1>", lambda e: command() if b.cget("cursor") == "hand2" else None)
        return b

    # ---------- moving between slides ----------

    def prev(self):
        if self.index > 0:
            self.goto(self.index - 1)

    def next(self):
        if self.index < COUNT - 1:
            self.goto(self.index + 1)
        else:
            self.have_key()

    def goto(self, i):
        """Slide to slide i. Pressing again mid-slide starts the new slide from where the strip is now."""
        self.index = max(0, min(COUNT - 1, i))
        self.anim = (time.perf_counter(), self.pos, float(self.index))
        self.update_nav()
        self.tick()

    def tick(self):
        if self.anim is None:
            return
        start, frm, to = self.anim
        t = min(1.0, (time.perf_counter() - start) * 1000 / SLIDE_MS)
        self.pos = frm + (to - frm) * (1 - (1 - t) ** 3)      # ease-out: quick start, soft stop
        self.layout()
        if t < 1.0:
            self.win.after(10, self.tick)
        else:
            self.anim = None

    def layout(self):
        # ▶ moves the strip left, so the next slide comes in from the right (and ◀ from the left).
        for i, label in enumerate(self.labels):
            x = round((i - self.pos) * IMG_W)
            if -IMG_W < x < IMG_W:
                label.place(x=x, y=0, width=IMG_W, height=IMG_H)
            else:
                label.place_forget()

    def update_nav(self):
        first, last = self.index == 0, self.index == COUNT - 1
        self.counter.config(text=f"Step {self.index + 1} of {COUNT}")
        self.prev_btn.config(fg=OFF if first else FG, cursor="arrow" if first else "hand2")
        self.next_btn.config(text="I have my key" if last else "▶", bg=BLUE if last else BTN)
        self.dots.delete("all")
        for i in range(COUNT):
            self.dots.create_oval(4 + i * 18, 3, 14 + i * 18, 13, fill=BLUE if i == self.index else OFF, outline="")

    # ---------- leaving ----------

    def have_key(self):
        self.win.destroy()
        self.on_have_key()

    def close(self):
        self.win.destroy()
        if self.on_close:
            self.on_close()

    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False
