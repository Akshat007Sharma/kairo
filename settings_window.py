"""Small settings window, opened from the gear on the bar or from the tray menu.

Changes apply straight away (no Save button). It talks to Kairo only through the
callbacks it is given, so it stays independent of the bar's code.
"""
import ctypes
import time
import tkinter as tk
from pathlib import Path

from PIL import Image, ImageDraw, ImageTk

from setup_window import ACCENT, BG, BLUE, BODY, BOLD, DIM, FG, SMALL, TITLE, button

WIN = "#1f1f23"   # window background; the panels on it use BG
TRACK = "#3c3c42"
MIN_OPACITY = 0.10        # background can get very see-through
MIN_TEXT_OPACITY = 0.40   # but the words must stay readable


class Slider(tk.Canvas):
    """A rounded slider you can drag or click."""
    W, H, PAD = 260, 28, 12

    def __init__(self, parent, lo, hi, value, on_change):
        super().__init__(parent, width=self.W, height=self.H, bg=BG, highlightthickness=0, bd=0, cursor="hand2")
        self.lo, self.hi, self.value, self.on_change = lo, hi, value, on_change
        self.bind("<Button-1>", self.drag)
        self.bind("<B1-Motion>", self.drag)
        self.redraw()

    def drag(self, event):
        span = self.W - 2 * self.PAD
        t = min(1.0, max(0.0, (event.x - self.PAD) / span))
        self.value = round(self.lo + (self.hi - self.lo) * t, 2)
        self.redraw()
        self.on_change(self.value)

    def redraw(self):
        self.delete("all")
        span = self.W - 2 * self.PAD
        x = self.PAD + span * (self.value - self.lo) / (self.hi - self.lo)
        mid = self.H / 2
        self.create_line(self.PAD, mid, self.W - self.PAD, mid, fill=TRACK, width=6, capstyle="round")
        self.create_line(self.PAD, mid, x, mid, fill=BLUE, width=6, capstyle="round")
        self.create_oval(x - 9, mid - 9, x + 9, mid + 9, fill="white", outline=BLUE, width=2)


class Toggle(tk.Canvas):
    """An on/off switch that slides."""
    W, H = 46, 26

    def __init__(self, parent, value, on_change):
        super().__init__(parent, width=self.W, height=self.H, bg=BG, highlightthickness=0, bd=0, cursor="hand2")
        self.value, self.on_change, self.pos = bool(value), on_change, 1.0 if value else 0.0
        self.anim = 0
        self.bind("<Button-1>", lambda e: self.flip())
        self.redraw()

    def flip(self):
        self.value = not self.value
        self.on_change(self.value)
        self.anim += 1
        mine, start, end = self.anim, self.pos, 1.0 if self.value else 0.0

        def step(k):
            if mine != self.anim:
                return
            self.pos = start + (end - start) * (1 - (1 - k / 6) ** 3)
            self.redraw()
            if k < 6:
                self.after(16, lambda: step(k + 1))
        step(1)

    def redraw(self):
        self.delete("all")
        h, w = self.H, self.W
        color = BLUE if self.value else TRACK
        self.create_oval(0, 0, h, h, fill=color, outline=color)
        self.create_oval(w - h, 0, w, h, fill=color, outline=color)
        self.create_rectangle(h / 2, 0, w - h / 2, h, fill=color, outline=color)
        x = 3 + (w - h) * self.pos
        self.create_oval(x, 3, x + h - 6, h - 3, fill="white", outline="white")


class SettingsWindow:
    """hooks: dict of callbacks supplied by Kairo (see Overlay.open_settings)."""

    def __init__(self, root, state, hooks):
        self.hooks = hooks
        self.cards = []
        self.win = tk.Toplevel(root)
        self.win.withdraw()   # build it hidden, so it never flashes in the wrong spot
        self.win.title("Kairo settings")
        self.win.configure(bg=WIN)
        self.win.resizable(False, False)
        try:
            self.win.iconbitmap(str(Path(__file__).parent / "kairo_logo_blue.ico"))
        except tk.TclError:
            pass
        self.win.attributes("-topmost", True)   # stay in front of the always-on-top bar

        pad = tk.Frame(self.win, bg=WIN)
        pad.pack(padx=22, pady=(18, 20))
        tk.Label(pad, text="Settings", bg=WIN, fg=FG, font=TITLE).pack(anchor="w", padx=4, pady=(0, 10))

        card = self.section(pad, "Appearance")
        self.percent = self.slider_row(card, "Background", MIN_OPACITY, state["opacity"], "opacity")
        self.text_percent = self.slider_row(card, "Words", MIN_TEXT_OPACITY, state["text_opacity"], "text_opacity",
                                            top=10)
        tk.Label(card, text="Each one changes only its own part of the bar.", bg=BG, fg=DIM,
                 font=SMALL).pack(anchor="w", pady=(4, 0))

        card = self.section(pad, "Answers")
        self.switch(card, "Read answers aloud", state["speak"], hooks["speak"])
        self.switch(card, "Skip the screenshot on short follow-ups", state["skip"], hooks["skip"],
                    note="Saves your Groq limit. “next” or “ok” are sent as text only.")

        card = self.section(pad, "Keys")
        keys = tk.Frame(card, bg=BG)
        keys.pack(anchor="w")
        button(keys, "Change Groq key", lambda: self.run("change_key")).pack(side="left", padx=(0, 8))
        button(keys, "Backup key", lambda: self.run("backup_key")).pack(side="left", padx=(0, 8))
        button(keys, "Remove key", lambda: self.run("remove_key")).pack(side="left")

        tk.Label(pad, text=f"Hotkey: {state['hotkey']}   (change it in config.json)", bg=WIN, fg=DIM,
                 font=SMALL).pack(anchor="w", padx=4, pady=(14, 0))

        self.round_cards()
        self.win.update_idletasks()
        w, h = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        self.x = (self.win.winfo_screenwidth() - w) // 2
        self.y = max(20, (self.win.winfo_screenheight() - h) // 2 - 40)
        self.style_frame()
        self.show()

    def show(self):
        """Fade in and rise a few pixels into the centre of the screen (about 0.15 s)."""
        self.win.attributes("-alpha", 0.0)
        self.win.geometry(f"+{self.x}+{self.y + 12}")
        self.win.deiconify()
        self.win.focus_force()
        start = time.perf_counter()

        def step():
            if not self.win.winfo_exists():
                return
            t = min(1.0, (time.perf_counter() - start) / 0.15)
            ease = 1 - (1 - t) ** 3
            self.win.attributes("-alpha", ease)
            self.win.geometry(f"+{self.x}+{self.y + round(12 * (1 - ease))}")
            if t < 1.0:
                self.win.after(10, step)
        step()

    def style_frame(self):
        """Dark title bar and rounded corners on Windows 11 (silently skipped where unsupported)."""
        try:
            hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id())
            on = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)   # immersive dark mode
            round_ = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(round_), 4)
        except Exception:
            pass

    def section(self, parent, text):
        """A small heading plus a rounded-looking panel; returns the panel to put controls in."""
        tk.Label(parent, text=text.upper(), bg=WIN, fg=BLUE, font=SMALL).pack(anchor="w", padx=6, pady=(14, 5))
        holder = tk.Canvas(parent, bg=WIN, highlightthickness=0, bd=0)
        holder.pack(fill="x")
        card = tk.Frame(holder, bg=BG)
        item = holder.create_window(18, 14, window=card, anchor="nw")
        self.cards.append((holder, card, item))
        return card

    def round_cards(self):
        """Give every panel the same width and a smooth rounded background (drawn with Pillow)."""
        self.win.update_idletasks()
        width = max(card.winfo_reqwidth() for _, card, _ in self.cards) + 36
        for holder, card, item in self.cards:
            height = card.winfo_reqheight() + 28
            big = Image.new("RGB", (width * 4, height * 4), WIN)
            ImageDraw.Draw(big).rounded_rectangle((0, 0, width * 4 - 1, height * 4 - 1), radius=14 * 4, fill=BG)
            holder.photo = ImageTk.PhotoImage(big.resize((width, height), Image.LANCZOS))
            holder.config(width=width, height=height)
            holder.create_image(0, 0, image=holder.photo, anchor="nw")
            holder.tag_lower("all")   # keep the picture under the panel's widgets
            holder.itemconfigure(item, width=width - 36)   # stretch rows so switches line up on the right

    def switch(self, parent, text, value, on_change, note=""):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text=text, bg=BG, fg=FG, font=BODY).pack(side="left")
        Toggle(row, value, on_change).pack(side="right", padx=(24, 0))
        if note:
            tk.Label(parent, text=note, bg=BG, fg=DIM, font=SMALL, wraplength=360, justify="left").pack(anchor="w", pady=(0, 6))

    def slider_row(self, card, text, lo, value, hook, top=0):
        row = tk.Frame(card, bg=BG)
        row.pack(fill="x", pady=(top, 0))
        tk.Label(row, text=text, bg=BG, fg=FG, font=BODY).pack(side="left")
        percent = tk.Label(row, text=f"{round(value * 100)}%", bg=BG, fg=DIM, font=BODY, width=5, anchor="e")
        percent.pack(side="right")

        def changed(v):
            percent.config(text=f"{round(v * 100)}%")
            self.hooks[hook](v)
        Slider(card, lo, 1.0, value, changed).pack(anchor="w", pady=(2, 0))
        return percent

    def run(self, name):
        self.hooks[name]()

    def alive(self):
        return self.win.winfo_exists()

    def bring_forward(self):
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
