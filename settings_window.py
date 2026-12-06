"""Small settings window, opened from the gear on the bar or from the tray menu.

Changes apply straight away (no Save button). It talks to Kairo only through the
callbacks it is given, so it stays independent of the bar's code.
"""
import tkinter as tk
from pathlib import Path

from setup_window import ACCENT, BG, BLUE, BODY, BOLD, DIM, FG, SMALL, TITLE, button

TRACK = "#3c3c42"
MIN_OPACITY = 0.30   # never let the bar become invisible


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
        self.win = tk.Toplevel(root)
        self.win.title("Kairo settings")
        self.win.configure(bg=BG)
        self.win.resizable(False, False)
        try:
            self.win.iconbitmap(str(Path(__file__).parent / "kairo_logo_blue.ico"))
        except tk.TclError:
            pass
        self.win.attributes("-topmost", True)   # stay in front of the always-on-top bar

        pad = tk.Frame(self.win, bg=BG)
        pad.pack(padx=28, pady=22)
        tk.Label(pad, text="Settings", bg=BG, fg=FG, font=TITLE).pack(anchor="w")

        self.section(pad, "Appearance")
        row = tk.Frame(pad, bg=BG)
        row.pack(fill="x", pady=(2, 0))
        tk.Label(row, text="Bar opacity", bg=BG, fg=FG, font=BODY).pack(side="left")
        self.percent = tk.Label(row, text="", bg=BG, fg=DIM, font=BODY, width=5, anchor="e")
        self.percent.pack(side="right")
        Slider(pad, MIN_OPACITY, 1.0, state["opacity"], self.opacity_changed).pack(anchor="w", pady=(4, 0))
        self.percent.config(text=f"{round(state['opacity'] * 100)}%")
        tk.Label(pad, text="Lower = more see-through. Applies to the bar right away.", bg=BG, fg=DIM,
                 font=SMALL).pack(anchor="w")

        self.section(pad, "Answers")
        self.switch(pad, "Read answers aloud", state["speak"], hooks["speak"])
        self.switch(pad, "Skip the screenshot on short follow-ups", state["skip"], hooks["skip"],
                    note="Saves your Groq limit. “next” or “ok” are sent as text only.")

        self.section(pad, "Keys")
        keys = tk.Frame(pad, bg=BG)
        keys.pack(anchor="w")
        button(keys, "Change Groq key", lambda: self.run("change_key")).pack(side="left", padx=(0, 8))
        button(keys, "Backup key", lambda: self.run("backup_key")).pack(side="left", padx=(0, 8))
        button(keys, "Remove key", lambda: self.run("remove_key")).pack(side="left")

        self.section(pad, "About")
        tk.Label(pad, text=f"Hotkey: {state['hotkey']}   (change it in config.json)", bg=BG, fg=DIM,
                 font=SMALL).pack(anchor="w")

        x = (self.win.winfo_screenwidth() - 440) // 2
        self.win.geometry(f"+{x}+{max(20, self.win.winfo_screenheight() // 6)}")

    def section(self, parent, text):
        tk.Label(parent, text=text.upper(), bg=BG, fg=BLUE, font=SMALL).pack(anchor="w", pady=(22, 6))

    def switch(self, parent, text, value, on_change, note=""):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text=text, bg=BG, fg=FG, font=BODY).pack(side="left")
        Toggle(row, value, on_change).pack(side="right", padx=(24, 0))
        if note:
            tk.Label(parent, text=note, bg=BG, fg=DIM, font=SMALL, wraplength=380, justify="left").pack(anchor="w")

    def opacity_changed(self, value):
        self.percent.config(text=f"{round(value * 100)}%")
        self.hooks["opacity"](value)

    def run(self, name):
        self.hooks[name]()

    def alive(self):
        return self.win.winfo_exists()

    def bring_forward(self):
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
