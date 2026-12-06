"""Kairo: press a hotkey, ask about what's on your screen.

Threads: Windows delivers the hotkey on its own thread, Groq calls run on
worker threads, and only the main thread touches the Tk window. They talk to
the main thread through a queue that the window checks every 50 ms.
"""
import ctypes
import ctypes.wintypes
import json
import os
import queue
import re
import traceback
import threading
import time
import tkinter as tk
from pathlib import Path

from assistant import ChatSession
from capture import grab_screen_as_base64
import groq
import pystray
from PIL import Image, ImageDraw, ImageTk

from hotkey import listen
from markdown_view import MarkdownWriter
from voice import Recorder, Speaker, speech_text, transcribe
from keystore import KEY_FILE, delete_key, key_source, load_key
from tkinter import messagebox
from screen_check import fingerprint, mentions_screen, needs_screenshot, screen_changed
from settings_window import MIN_OPACITY, MIN_TEXT_OPACITY, SettingsWindow
from icons import IconButton
from setup_window import SetupWindow

CONFIG = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))

# Make Windows report real pixel sizes, so the bar isn't blurry or misplaced on scaled screens.
ctypes.windll.shcore.SetProcessDpiAwareness(2)
user32 = ctypes.windll.user32

LAYOUT_FILE = KEY_FILE.parent / "window.json"   # remembers where you put the bar and how big it is
MIN_W, MIN_H = 360, 110
PILL_W, PILL_H = 420, 36   # size of the rounded question box

FG, DIM, ACCENT = "#ececec", "#9a9a9f", "#3c3c42"
# The bar is two windows stacked exactly on top of each other, so background and words fade separately:
#   - a plain dark "backing" window behind (its see-through level = the Background slider)
#   - the window with the words in front. Every pixel of colour KEY in it is made fully
#     transparent by Windows, so only words, icons and chips are drawn (its level = the Words slider).
# KEY is one step away from the backing colour, so the soft edges of letters blend into it cleanly.
BACK_BG = "#2a2a2e"
BG = KEY = "#2a2a2f"
FIELD = "#3b3b42"     # the question box, so it stays visible and clickable
FONT = ("Segoe UI Variable Text Semibold", 12)   # the Windows 11 UI font; semibold stays readable on a see-through bar
SMALL = ("Segoe UI Variable Text Semibold", 9)


def rate_limit_message(e) -> str:
    """Turn Groq's 429 error into one plain sentence: which limit, and how long to wait."""
    text = str(e).lower()
    wait = None
    try:
        wait = float(e.response.headers.get("retry-after", ""))
    except (AttributeError, TypeError, ValueError):
        pass
    if wait is None:
        found = re.search(r"try again in ([\dhms.]+)", text)  # e.g. "try again in 7.5s" or "2m3s"
        wait_text = found.group(1) if found else None
    else:
        wait_text = f"{wait:.0f}s" if wait < 120 else f"{wait / 60:.0f} min"
    if "per day" in text:
        return "Groq's daily free limit is used up. It resets later" + (f" (in about {wait_text})." if wait_text else ".")
    return "Groq limit hit (too many questions too fast). Wait " + (wait_text or "a few seconds") + " and ask again."


def window_title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


class Overlay:
    def __init__(self):
        self.events = queue.Queue()  # messages from other threads to the UI
        self.session = None          # current ChatSession, or None when closed
        self.speak_on = False  # read answers aloud (off until you switch it on)
        self.recording = False
        self.recorder, self.speaker = Recorder(), Speaker(CONFIG.get("tts_voice", "en-US-AvaNeural"), CONFIG.get("tts_rate", "+0%"), CONFIG.get("tts_local_voice", ""))
        self.width, self.user_height = 800, None   # user_height stays None until you resize by hand
        self.left, self.bottom = None, None        # None = default spot (bottom centre)
        try:
            saved = json.loads(LAYOUT_FILE.read_text(encoding="utf-8"))
            self.width, self.user_height = saved["width"], saved["height"]
            self.left, self.bottom = saved["left"], saved["bottom"]
            self.speak_on = saved.get("speak", False)
            if "opacity" in saved:  # settings you changed in the settings window win over config.json
                CONFIG["opacity"] = min(1.0, max(MIN_OPACITY, float(saved["opacity"])))
            if "text_opacity" in saved:
                CONFIG["text_opacity"] = min(1.0, max(MIN_TEXT_OPACITY, float(saved["text_opacity"])))
            if "skip" in saved:
                CONFIG["skip_screenshot_for_replies"] = bool(saved["skip"])
        except Exception:
            pass
        self.target, self.shown, self.typing, self.last_lines = "", 0, False, 0
        self.y_offset, self.anim_id = 0, 0      # for the slide animation
        self.thinking, self.think_i = False, 0
        self.minimized = False  # hidden but the chat is kept
        self.final = False      # True once the whole answer has arrived
        self.setup = None            # the first-run key window, while it is open
        self.settings = None         # the settings window, while it is open
        self.previous_window = None  # the app you were in, so Esc can give focus back

        self.root = tk.Tk()
        self.root.overrideredirect(True)        # no title bar or borders
        self.root.attributes("-topmost", True)  # always on top
        self.root.attributes("-transparentcolor", KEY)  # KEY-coloured pixels are see-through (and click-through)
        self.root.configure(bg=BG)
        CONFIG.setdefault("text_opacity", 1.0)
        self.vis = 0.0   # 0 = hidden, 1 = fully shown (multiplied with both sliders)

        # The dark backing window. Clicks that fall through the front window land here.
        self.back = tk.Toplevel(self.root)
        self.back.overrideredirect(True)
        self.back.attributes("-topmost", True)
        self.back.configure(bg=BACK_BG)
        self.back.withdraw()
        self.back_canvas = tk.Canvas(self.back, bg=BACK_BG, highlightthickness=0, bd=0, width=1, height=1)
        self.back_canvas.pack(fill="both", expand=True)
        big = Image.new("RGB", (PILL_W * 4, PILL_H * 4), BACK_BG)
        ImageDraw.Draw(big).rounded_rectangle((0, 0, PILL_W * 4 - 1, PILL_H * 4 - 1), radius=PILL_H * 2, fill=FIELD)
        self.pill_photo = ImageTk.PhotoImage(big.resize((PILL_W, PILL_H), Image.LANCZOS))
        self.pill_item = self.back_canvas.create_image(0, 0, image=self.pill_photo, anchor="nw")
        self.back.bind("<Motion>", self.back_hover)
        self.back.bind("<ButtonPress-1>", self.back_press)
        self.back.bind("<B1-Motion>", self.back_drag)
        self.back.bind("<ButtonRelease-1>", self.back_release)

        # Header: "Kairo" on the left, a chip with the current question / hint on the right.
        header = tk.Frame(self.root, bg=BG)
        header.pack(side="top", fill="x", padx=14, pady=(10, 0))
        self.dot = tk.Label(header, text="●", bg=BG, fg=FG, font=SMALL)   # pulses while thinking
        self.dot.pack(side="left")
        title = tk.Label(header, text=" Kairo", bg=BG, fg=FG, font=("Segoe UI Variable Text Semibold", 10))
        title.pack(side="left")
        for kind, command in (("close", self.close), ("minimize", self.minimize), ("gear", self.open_settings)):  # packed right-to-left
            IconButton(header, kind, command, BG, size=26).pack(side="right", padx=1)
        self.status = tk.Label(header, bg=ACCENT, fg=FG, font=SMALL, padx=10, pady=2)
        self.status.pack(side="right")
        # Drag the bar by its header.
        for widget in (header, title, self.dot):
            widget.config(cursor="fleur")
            widget.bind("<ButtonPress-1>", self.start_drag)
            widget.bind("<B1-Motion>", self.do_drag)
            widget.bind("<ButtonRelease-1>", lambda e: self.save_layout())

        # Answer area (hidden until there is something to show).
        self.answer = tk.Text(self.root, bg=BG, fg=FG, font=FONT, wrap="word",
                              height=1, bd=0, padx=14, pady=8, state="disabled",
                              highlightthickness=0, spacing2=3, spacing3=0)
        self.md = MarkdownWriter(self.answer)  # renders **bold**, bullets and ``` text diagrams
        # Shift + mouse wheel scrolls wide diagrams sideways.
        self.answer.bind("<Shift-MouseWheel>",
                         lambda e: self.answer.xview_scroll(-1 if e.delta > 0 else 1, "units"))

        # Input row at the bottom: mic + speaker on the left, question box in the middle, send on the right.
        row = tk.Frame(self.root, bg=BG)
        row.pack(side="bottom", fill="x", padx=12, pady=(2, 10))
        # Resize by dragging the little corner handle.
        grip = tk.Label(row, text="◢", bg=BG, fg=DIM, font=("Segoe UI", 9), cursor="size_nw_se")
        grip.pack(side="right", anchor="s")
        self.make_resize_zone(grip, "se")
        send = IconButton(row, "send", lambda: self.on_submit(), BG, size=30, disc="#5b8def")
        send.pack(side="right", padx=(8, 0))
        self.mic_btn = IconButton(row, "mic", lambda: self.toggle_mic(), BG, size=30)
        self.mic_btn.pack(side="left", padx=(0, 2))
        self.spk_btn = IconButton(row, "speaker_off", lambda: self.toggle_speaker(), BG, size=30)
        self.spk_btn.pack(side="left")
        self.update_voice_buttons()
        # The question box: a rounded pill of fixed width. Its grey shape is drawn on the backing
        # window (so its edges blend smoothly); this transparent frame only holds the text field.
        self.pill = tk.Frame(row, width=PILL_W, height=PILL_H, bg=BG)
        self.pill.pack(side="left", expand=True)   # centred between the voice icons (left) and send (right)
        self.pill.pack_propagate(False)
        self.entry = tk.Entry(self.pill, bg=BG, fg=FG, insertbackground=FG, font=FONT,
                              bd=0, relief="flat", highlightthickness=0,
                              # keep the same colours when disabled (while waiting for an answer)
                              disabledbackground=BG, disabledforeground=DIM,
                              readonlybackground=BG, selectbackground="#555a70", selectforeground=FG)
        self.entry.pack(fill="x", expand=True, padx=PILL_H // 2)

        # Invisible strips along every edge and corner, like a normal window frame.
        cursors = {"n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
                   "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
                   "nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw"}
        t, c = 5, 12  # strip thickness, corner size (pixels)
        zones = {  # edge: (relx, rely, relwidth, relheight, x, y, width, height)
            "n":  dict(relx=0, rely=0, relwidth=1, height=t, x=c, width=-2 * c),
            "s":  dict(relx=0, rely=1, relwidth=1, height=t, y=-t, x=c, width=-2 * c),
            "w":  dict(relx=0, rely=0, relheight=1, width=t, y=c, height=-2 * c),
            "e":  dict(relx=1, rely=0, relheight=1, width=t, x=-t, y=c, height=-2 * c),
            "nw": dict(relx=0, rely=0, width=c, height=c),
            "ne": dict(relx=1, rely=0, width=c, height=c, x=-c),
            "sw": dict(relx=0, rely=1, width=c, height=c, y=-c),
            "se": dict(relx=1, rely=1, width=c, height=c, x=-c, y=-c),
        }
        for edge, place_args in zones.items():
            zone = tk.Frame(self.root, bg=BG, cursor=cursors[edge])
            zone.place(**place_args)
            self.make_resize_zone(zone, edge)

        self.entry.bind("<Return>", self.on_submit)
        self.root.bind("<Escape>", lambda e: self.close())

        self.root.withdraw()  # start hidden
        self.root.after(50, self.poll_events)

    # ---------- open / close ----------

    def on_hotkey(self):
        """Main thread. Decide what the hotkey does right now."""
        if self.minimized and self.session is not None:
            self.restore()
            return
        is_open = self.root.state() != "withdrawn"
        if is_open and CONFIG["hotkey_while_open"] == "keep_chat":
            self.focus()
            return
        self.open_new_chat()

    def open_setup(self, start="ask"):
        """Show the window that asks for the Groq key (with the how-to-get-one slideshow)."""
        if self.setup is not None and self.setup.alive():
            self.setup.bring_forward()
            return
        self.setup = SetupWindow(self.root, self.open_new_chat, start)

    def open_settings(self):
        """Show the settings window (changes apply immediately and are remembered)."""
        if self.settings is not None and self.settings.alive():
            self.settings.bring_forward()
            return
        state = {"opacity": CONFIG["opacity"], "text_opacity": CONFIG["text_opacity"], "speak": self.speak_on, "hotkey": CONFIG["hotkey"],
                 "skip": CONFIG.get("skip_screenshot_for_replies", True)}
        hooks = {"opacity": self.apply_opacity, "text_opacity": self.apply_text_opacity, "speak": self.set_speak, "skip": self.set_skip,
                 "change_key": lambda: self.open_setup("key"),
                 "backup_key": lambda: self.open_setup("backup"),
                 "remove_key": self.remove_key}
        self.settings = SettingsWindow(self.root, state, hooks)

    def apply_opacity(self, value):
        """Background slider: only the dark backing window changes."""
        CONFIG["opacity"] = value
        self.set_alpha(self.vis)   # the bar changes while you drag the slider
        self.save_layout()

    def apply_text_opacity(self, value):
        """Words slider: only the front window (words, icons, question box) changes."""
        CONFIG["text_opacity"] = value
        self.set_alpha(self.vis)
        self.save_layout()

    def set_alpha(self, vis):
        """Show both windows at `vis` (0..1) of their slider levels."""
        self.vis = vis
        self.root.attributes("-alpha", vis * CONFIG["text_opacity"])
        self.back.attributes("-alpha", vis * CONFIG["opacity"])

    # ---------- the backing window: clicks on empty parts of the bar land here ----------

    def back_edge(self, event):
        """Which edge/corner the mouse is on ("" = the middle)."""
        w, h, m = self.back.winfo_width(), self.back.winfo_height(), 7
        edge = ("n" if event.y < m else "s" if event.y > h - m else "") + \
               ("w" if event.x < m else "e" if event.x > w - m else "")
        return edge

    def in_pill(self, event):
        x, y = self.back_canvas.coords(self.pill_item)
        return x <= event.x <= x + PILL_W and y <= event.y <= y + PILL_H

    def sync_pill(self):
        """Move the grey pill on the backing window to sit exactly under the text field."""
        self.root.update_idletasks()
        x = y = 0
        widget = self.pill
        while widget is not self.root:   # add up positions inside each parent (window position doesn't matter)
            x, y = x + widget.winfo_x(), y + widget.winfo_y()
            widget = widget.master
        self.back_canvas.coords(self.pill_item, x, y)

    def back_hover(self, event):
        if self.in_pill(event):
            self.back.config(cursor="xterm")
            return
        cursors = {"n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "e": "sb_h_double_arrow",
                   "w": "sb_h_double_arrow", "nw": "size_nw_se", "se": "size_nw_se",
                   "ne": "size_ne_sw", "sw": "size_ne_sw", "": "fleur"}
        self.back.config(cursor=cursors[self.back_edge(event)])

    def back_press(self, event):
        if self.in_pill(event):   # a click on the question box (between letters): just put the cursor there
            self.back_mode = "pill"
            self.focus()
            return
        self.back_mode = self.back_edge(event)
        if self.back_mode:
            self.start_resize(event, self.back_mode)
        else:
            self.start_drag(event)   # empty space: drag the whole bar

    def back_drag(self, event):
        if self.back_mode == "pill":
            return
        if self.back_mode:
            self.do_resize(event)
        else:
            self.do_drag(event)

    def back_release(self, event):
        self.save_layout()
        self.stack_back()
        if self.entry.cget("state") == "normal":
            self.focus()

    def stack_back(self):
        """Keep the backing window directly under the words window, never above it."""
        front = user32.GetParent(self.root.winfo_id())
        back = user32.GetParent(self.back.winfo_id())
        user32.SetWindowPos(back, front, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # NOSIZE | NOMOVE | NOACTIVATE

    def set_speak(self, on):
        self.speak_on = on
        if not on:
            self.speaker.stop()
        self.update_voice_buttons()
        self.save_layout()

    def set_skip(self, on):
        CONFIG["skip_screenshot_for_replies"] = on
        self.save_layout()

    def remove_key(self):
        """Forget the saved Groq key (after asking), then show the setup window so a new one can be entered."""
        source = key_source()
        if source == "env":
            messagebox.showinfo("Kairo", "Your key comes from the GROQ_API_KEY environment variable, "
                                "so Kairo can't remove it. Delete that variable in Windows settings instead.")
            return
        if source != "file":
            messagebox.showinfo("Kairo", "No API key is saved.")
            return
        if not messagebox.askyesno("Kairo", "Remove the saved Groq API key from this PC? "
                                   "You will need to enter a key again to use Kairo."):
            return
        delete_key()
        self.close()
        self.open_setup("ask")

    def open_new_chat(self):
        if not load_key():
            self.open_setup()  # no key yet: nothing can be asked until there is one
            return
        was_visible = self.root.state() != "withdrawn"
        self.minimized = False
        self.anim_id += 1  # cancel any fade that is still running
        if not was_visible:
            # The window in front right now is the one you are looking at: remember it,
            # so Esc can return to it and the bar can show what it will look at.
            self.previous_window = user32.GetForegroundWindow()
            owner = ctypes.wintypes.DWORD()
            user32.GetWindowThreadProcessId(self.previous_window, ctypes.byref(owner))
            if owner.value == os.getpid():
                self.previous_window = None  # that is our own hidden window, not the app you were using
        title = window_title(self.previous_window) if self.previous_window else ""

        screenshot = ""
        if CONFIG["capture_when"] == "hotkey":
            screenshot = self.capture_now() if was_visible else grab_screen_as_base64(CONFIG["max_image_width"])
        # Nothing is sent yet: a screenshot only goes out together with a question.
        self.session = ChatSession(CONFIG, screenshot)

        self.thinking = False
        self.dot.config(fg=FG)
        self.set_answer("")
        self.entry.config(state="normal")
        self.entry.delete(0, "end")
        verb = "Captured" if CONFIG["capture_when"] == "hotkey" else "Ready"
        self.status.config(text=f"{verb}: " + (title[:45] or "screen"))
        if was_visible:
            self.set_alpha(1.0)
            self.y_offset = 0
            self.place_window()
            self.focus()
        else:
            self.fade_in()

    def close(self):
        """Close the bar and forget the chat."""
        self.session = None
        self.minimized = False
        self.thinking = False
        self.stop_voice()
        self.fade_out()

    def minimize(self):
        """Hide the bar but keep the chat. The hotkey brings it back exactly as it was."""
        if self.root.state() == "withdrawn":
            return
        self.minimized = True
        self.fade_out()

    def restore(self):
        self.minimized = False
        self.previous_window = user32.GetForegroundWindow()
        owner = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(self.previous_window, ctypes.byref(owner))
        if owner.value == os.getpid():
            self.previous_window = None
        self.set_answer(self.target)  # an answer may have finished while the bar was hidden: show it in full
        self.fade_in()
        if self.session is not None and not self.thinking and self.entry.cget("state") == "normal":
            self.entry.focus_force()

    # ---------- animations ----------

    def animate(self, ms, step, done=None):
        """Call step(progress) from 0 to 1 over ms milliseconds. A newer animation cancels this one."""
        self.anim_id += 1
        my_id, start = self.anim_id, time.perf_counter()

        def tick():
            if my_id != self.anim_id:
                return
            t = min(1.0, (time.perf_counter() - start) * 1000 / ms)
            step(t)
            if t < 1.0:
                self.root.after(10, tick)
            elif done:
                done()
        tick()

    def fade_in(self):
        """Fade in while sliding up a few pixels."""
        self.y_offset = 14
        self.set_alpha(0.0)
        self.back.deiconify()
        self.root.deiconify()
        self.round_corners()
        self.place_window()
        self.focus()
        def step(t):
            ease = 1 - (1 - t) ** 3  # starts fast, settles gently
            self.set_alpha(ease)
            self.y_offset = round(14 * (1 - ease))
            self.place_window()
        self.animate(170, step)

    def fade_out(self):
        start = self.vis

        def step(t):
            self.set_alpha(start * (1 - t))
            self.y_offset = round(10 * t)
            self.place_window()

        def done():
            self.root.withdraw()
            self.back.withdraw()
            self.y_offset = 0
            if self.previous_window:
                user32.SetForegroundWindow(self.previous_window)  # back to your slides
        self.animate(130, step, done)

    # ---------- voice ----------

    def update_voice_buttons(self):
        self.spk_btn.configure_icon("speaker" if self.speak_on else "speaker_off", FG if self.speak_on else DIM)
        self.mic_btn.configure_icon(color="#ff5f5f" if self.recording else DIM)

    def stop_voice(self):
        """Cancel any recording and stop speaking."""
        self.recorder.cancel()
        self.recording = False
        self.speaker.stop()
        self.update_voice_buttons()

    def toggle_speaker(self):
        self.speak_on = not self.speak_on
        if not self.speak_on:
            self.speaker.stop()
        self.update_voice_buttons()
        self.save_layout()

    def toggle_mic(self):
        """First click starts recording, second click stops and sends what you said."""
        if self.session is None:
            return
        if self.recording:
            wav = self.recorder.stop()
            self.recording = False
            self.update_voice_buttons()
            if not wav:
                self.status.config(text="Too short, try again")
                return
            self.status.config(text="Transcribing…")
            threading.Thread(target=self.transcribe_in_background, args=(self.session, wav), daemon=True).start()
            return
        self.speaker.stop()  # do not record the voice reading to you
        try:
            self.recorder.start()
        except Exception as e:  # no microphone, or Windows is blocking microphone access
            self.status.config(text="Mic error: " + str(e)[:60])
            return
        self.recording = True
        self.update_voice_buttons()
        self.status.config(text="Listening… click the mic again when done")

    def transcribe_in_background(self, session, wav):
        """Worker thread. Never touch Tk here, only the queue."""
        try:
            text = transcribe(wav, CONFIG["stt_model"])
        except Exception as e:
            self.events.put(("transcript_error", session, str(e)))
            return
        self.events.put(("transcript", session, text))

    def think_tick(self):
        """While waiting for an answer: animated dots in the chip and a pulsing dot in the header."""
        if not self.thinking:
            return
        n = self.think_i % 4
        self.status.config(text="Thinking" + "." * n + "\u2007" * (3 - n) + "  " + self.think_q[:40])
        self.dot.config(fg=FG if self.think_i % 2 == 0 else DIM)
        self.think_i += 1
        self.root.after(350, self.think_tick)

    def stop_thinking(self):
        self.thinking = False
        self.dot.config(fg=FG)

    def round_corners(self):
        """Ask Windows 11 for smooth rounded corners on the backing window. Needs the real top-level handle."""
        hwnd = user32.GetParent(self.back.winfo_id())
        corner = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
        ex = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, ex | 0x08000000)   # WS_EX_NOACTIVATE: clicking it never steals focus

    def work_area(self):
        work = ctypes.wintypes.RECT()
        user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)  # SPI_GETWORKAREA
        return work

    def place_window(self):
        """Put the bar where the user left it (or bottom centre the first time).

        The bottom edge stays fixed, so a growing answer expands upwards.
        """
        self.root.update_idletasks()
        work = self.work_area()
        width = max(MIN_W, min(self.width, work.right - work.left))
        height = self.user_height or self.root.winfo_reqheight()
        height = max(MIN_H, min(height, work.bottom - work.top))
        left = self.left if self.left is not None else (work.left + work.right - width) // 2
        bottom = self.bottom if self.bottom is not None else work.bottom - 16
        # keep it fully on screen
        left = max(work.left, min(left, work.right - width))
        bottom = max(work.top + height, min(bottom, work.bottom))
        geometry = f"{width}x{height}+{left}+{bottom - height + self.y_offset}"
        self.root.geometry(geometry)
        self.back.geometry(geometry)
        if self.root.state() != "withdrawn":
            self.stack_back()
        self.root.after_idle(self.sync_pill)

    def start_drag(self, event):
        self.drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def do_drag(self, event):
        self.left = event.x_root - self.drag_offset[0]
        self.bottom = event.y_root - self.drag_offset[1] + self.root.winfo_height()
        self.place_window()

    def make_resize_zone(self, widget, edge):
        widget.bind("<ButtonPress-1>", lambda e: self.start_resize(e, edge))
        widget.bind("<B1-Motion>", self.do_resize)
        widget.bind("<ButtonRelease-1>", lambda e: self.save_layout())

    def start_resize(self, event, edge):
        self.resize_start = (event.x_root, event.y_root, self.root.winfo_x(), self.root.winfo_y(),
                             self.root.winfo_width(), self.root.winfo_height(), edge)

    def do_resize(self, event):
        x0, y0, left0, top0, w0, h0, edge = self.resize_start
        dx, dy = event.x_root - x0, event.y_root - y0
        left, top, w, h = left0, top0, w0, h0
        if "e" in edge:
            w = max(MIN_W, w0 + dx)
        if "w" in edge:
            w = max(MIN_W, w0 - dx)
            left = left0 + w0 - w   # right edge stays put while the left edge follows the cursor
        if "s" in edge:
            h = max(MIN_H, h0 + dy)
        if "n" in edge:
            h = max(MIN_H, h0 - dy)
            top = top0 + h0 - h
        self.width, self.user_height = w, h
        self.left, self.bottom = left, top + h
        self.place_window()

    def save_layout(self):
        try:
            LAYOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAYOUT_FILE.write_text(json.dumps({
                "width": self.width, "height": self.user_height,
                "left": self.left, "bottom": self.bottom, "speak": self.speak_on,
                "opacity": CONFIG["opacity"], "text_opacity": CONFIG["text_opacity"],
                "skip": CONFIG.get("skip_screenshot_for_replies", True)}), encoding="utf-8")
        except OSError:
            pass

    def focus(self):
        """Pull keyboard focus to the bar without a click.

        Windows normally blocks background apps from stealing focus. Attaching
        to the foreground window's input thread for a moment is the standard
        way around that.
        """
        hwnd = user32.GetParent(self.root.winfo_id())
        fg_thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
        our_thread = ctypes.windll.kernel32.GetCurrentThreadId()
        user32.AttachThreadInput(our_thread, fg_thread, True)
        user32.SetForegroundWindow(hwnd)
        user32.AttachThreadInput(our_thread, fg_thread, False)
        self.entry.focus_force()

    # ---------- asking ----------

    def on_submit(self, _event=None):
        question = self.entry.get().strip()
        if not question or self.session is None:
            return
        session = self.session
        self.speaker.stop()
        text_only, retry_shot = False, ""
        if CONFIG["capture_when"] == "ask":
            saving = CONFIG.get("skip_screenshot_for_replies", True)
            if saving and not needs_screenshot(question, len(session.messages) > 1):
                screenshot, text_only = "", True  # "next", "ok"...: about the last answer, not the screen
            else:
                screenshot = self.capture_now()  # a fresh picture, taken right now
                print_now = fingerprint(screenshot)
                same_screen = (saving and len(session.messages) > 1 and not mentions_screen(question)
                               and not screen_changed(session.last_print, print_now))
                if same_screen:
                    # Same thing on screen as last time: ask with text only. If the model says it needs
                    # to look again, the screenshot we just took is sent then.
                    screenshot, retry_shot, text_only = "", screenshot, True
                else:
                    session.last_print = print_now
        else:
            screenshot = session.screenshot_b64 if len(session.messages) == 1 else ""
        self.entry.delete(0, "end")
        self.entry.config(state="disabled")
        self.thinking, self.think_i, self.think_q = True, 0, question
        self.think_tick()
        threading.Thread(target=self.ask_in_background, args=(session, question, screenshot, text_only, retry_shot),
                         daemon=True).start()

    def capture_now(self) -> str:
        """Make the bar invisible for a moment, screenshot the screen behind it, bring it back.

        Making it transparent (instead of hiding it) is instant and keeps keyboard focus.
        """
        self.anim_id += 1
        self.set_alpha(0.0)
        self.root.update()
        time.sleep(0.06)  # let Windows draw one frame without the bar
        shot = grab_screen_as_base64(CONFIG["max_image_width"])
        self.set_alpha(1.0)
        return shot

    def ask_in_background(self, session, question, screenshot, text_only=False, retry_shot=""):
        """Worker thread. Never touch Tk here, only the queue."""
        try:
            answer = session.ask(
                question, screenshot, text_only=text_only, retry_shot=retry_shot,
                on_text=lambda t: self.events.put(("partial", session, t)))
        except groq.RateLimitError as e:  # Groq said "too many requests" even after its own 2 retries
            answer = "Error: " + rate_limit_message(e)
        except groq.APIConnectionError:
            answer = "Error: Can't reach Groq. Check your internet and ask again."
        except Exception as e:
            answer = f"Error: {e}"
        self.events.put(("answer", session, question, answer))

    # ---------- main-thread plumbing ----------

    def poll_events(self):
        latest_partial = None
        while not self.events.empty():
            kind, *data = self.events.get()
            if kind == "quit":
                self.root.destroy()
                return
            if kind == "hotkey":
                self.on_hotkey()
            elif kind == "setup":
                self.open_setup("key")
            elif kind == "settings":
                self.open_settings()
            elif kind == "backup_setup":
                self.open_setup("backup")
            elif kind == "remove_key":
                self.remove_key()
            elif kind == "partial":
                session, text = data
                latest_partial = (session, text)  # only draw the newest, skip the stale ones
                if session is self.session and self.thinking:
                    self.stop_thinking()
                    self.status.config(text=self.think_q[:60] + ("…" if len(self.think_q) > 60 else ""))
            elif kind == "transcript":
                session, text = data
                if session is self.session:
                    if not text:
                        self.status.config(text="Didn't catch that, try again")
                    else:
                        self.entry.delete(0, "end")
                        self.entry.insert(0, text)
                        if CONFIG["voice_auto_send"]:
                            self.on_submit()
                        else:
                            self.status.config(text="Check it, then press Enter")
            elif kind == "transcript_error":
                session, message = data
                if session is self.session:
                    self.status.config(text="Mic error: " + message[:60])
            elif kind == "answer":
                session, question, answer = data
                latest_partial = None  # the final answer replaces any partial text
                if session is self.session:
                    self.stop_thinking()  # ignore answers for a chat that was closed
                    self.final = True
                    self.type_answer(answer)
                    if self.speak_on and not answer.startswith("Error:"):
                        self.speaker.speak(speech_text(answer))
                    note = "Backup model: " if getattr(session, "used_backup", False) else ""
                    if getattr(session, "text_only_last", False):
                        note += "No new screenshot: "
                    self.status.config(text=note + question[:60 - len(note)] + ("…" if len(question) > 60 - len(note) else ""))
                    self.entry.config(state="normal")
                    self.entry.focus_force()
        if latest_partial and latest_partial[0] is self.session and latest_partial[1]:
            self.type_answer(latest_partial[1])
        self.root.after(15, self.poll_events)

    # ---------- answer text (typewriter effect) ----------

    def set_answer(self, text):
        """Show text immediately, replacing whatever was there. Also resets the typewriter."""
        self.target, self.shown = text, len(text)
        self.final = bool(text)  # an empty reset is not a finished answer
        self.answer.config(state="normal")
        self.answer.delete("1.0", "end")
        self.answer.config(state="disabled")
        self.md.reset()
        self.md.write(text)
        if text:
            self.md.flush()
        self.fit_answer()

    def type_answer(self, text):
        """Reveal text a few letters at a time. Streamed chunks arrive in bursts;
        this smooths them into a steady flow."""
        if not text.startswith(self.target[:self.shown]):
            was_final = self.final
            self.set_answer("")  # the text changed under us (e.g. hidden reasoning removed): restart
            self.final = was_final
        self.target = text
        if not self.typing:
            self.typing = True
            self.root.after(1, self.type_tick)

    def type_tick(self):
        backlog = len(self.target) - self.shown
        if backlog <= 0 or self.root.state() == "withdrawn":
            self.typing = False
            if backlog <= 0 and self.final:
                self.md.flush()
            return
        step = min(4, max(1, backlog // 40))  # 1 letter per tick normally; a little faster if far behind
        new = self.target[self.shown:self.shown + step]
        self.shown += step
        self.md.write(new)
        self.answer.see("end")
        self.fit_answer()
        self.root.after(14, self.type_tick)  # about 70 letters per second

    def fit_answer(self):
        """Show/hide the answer box and size the window to fit it."""
        if not self.target:
            self.answer.pack_forget()
            self.last_lines = 0
        else:
            if not self.answer.winfo_ismapped():
                self.answer.config(height=1)
                self.answer.pack(side="top", fill="both", expand=True)
                self.place_window()
                self.root.update()
            lines = self.answer.count("1.0", "end", "displaylines")[0]
            if lines != self.last_lines:  # only re-layout when a line is added
                self.last_lines = lines
                # Auto-size only until you resize by hand; after that the window size is yours.
                self.answer.config(height=1 if self.user_height else min(max(lines, 1), 14))
                self.place_window()
        if self.root.state() != "withdrawn" and not self.target:
            self.place_window()


def start_tray(overlay):
    """Tray icon (bottom-right of the taskbar) so there is a way to quit without a console."""
    img = Image.open(Path(__file__).parent / "kairo_icon.png")  # the Kairo logo
    menu = pystray.Menu(
        pystray.MenuItem("Ask about my screen", lambda: overlay.events.put(("hotkey",)), default=True),
        pystray.MenuItem("Settings", lambda: overlay.events.put(("settings",))),
        pystray.MenuItem("Change API key", lambda: overlay.events.put(("setup",))),
        pystray.MenuItem("Backup key (OpenRouter)", lambda: overlay.events.put(("backup_setup",))),
        pystray.MenuItem("Remove saved API key", lambda: overlay.events.put(("remove_key",))),
        pystray.MenuItem("Quit Kairo", lambda: overlay.events.put(("quit",))),
    )
    icon = pystray.Icon("Kairo", img, f"Kairo ({CONFIG['hotkey']})", menu)
    icon.run_detached()
    return icon


def main():
    overlay = Overlay()
    listen(CONFIG["hotkey"], lambda: overlay.events.put(("hotkey",)))
    tray = start_tray(overlay)
    # One-time hint so launching never feels like "nothing happened".
    overlay.root.after(1200, lambda: tray.notify(f"Press {CONFIG['hotkey']} to ask about your screen.", "Kairo is ready"))
    if not load_key():
        overlay.events.put(("hotkey",))  # no key yet: open the key window straight away
    try:
        overlay.root.mainloop()
    finally:
        tray.stop()


if __name__ == "__main__":
    # Runs without a console window, so errors go to a log file and a popup instead.
    try:
        main()
    except BaseException as e:  # noqa: BLE001
        if not isinstance(e, (KeyboardInterrupt, SystemExit)) or (isinstance(e, SystemExit) and e.code):
            log = KEY_FILE.parent / "kairo.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(traceback.format_exc(), encoding="utf-8")
            ctypes.windll.user32.MessageBoxW(None, str(e) or "Kairo crashed.", "Kairo", 0x10)
