"""Kairo: press a hotkey, ask about what's on your screen.

Threads: Windows delivers the hotkey on its own thread, Groq calls run on
worker threads, and only the main thread touches the Tk window. They talk to
the main thread through a queue that the window checks every 50 ms.
"""
import json
import os
import queue
import re
import sys
import traceback
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path

from assistant import ChatSession
from capture import grab_screen_as_base64
import groq
from PIL import Image, ImageDraw, ImageTk

from hotkey import listen
from markdown_view import MarkdownWriter
from voice import Recorder, Speaker, speech_chunks, speech_text, transcribe
from keystore import KEY_FILE, delete_key, key_source, load_backup_key, load_key
import webbrowser
from tkinter import messagebox
from screen_check import fingerprint, mentions_screen, needs_screenshot, screen_changed
from settings_window import MIN_OPACITY, MIN_TEXT_OPACITY, SettingsWindow
from icons import IconButton
from setup_window import SetupWindow
import desktop
from desktop import MAC

CONFIG = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))

desktop.setup_process()   # Windows: real pixel sizes on scaled screens, so the bar isn't blurry

LAYOUT_FILE = KEY_FILE.parent / "window.json"   # remembers where you put the bar and how big it is
MIN_W, MIN_H = 420, 118
DEFAULT_W = 1100           # first-run width (you can drag the edges; it is remembered)
RADIUS = 26                # corner roundness of the bar
PILL_H = 48                # height of the rounded question box

# Colours (the "midnight glass" look from the promo video).
# The bar is two windows stacked exactly on top of each other, so background and words fade separately:
#   - a dark navy "backing" window behind (its see-through level = the Background slider).
#     It draws the rounded bar, its thin light border and the question box.
#   - the window with the words in front. Every pixel of colour KEY in it is made fully
#     transparent by Windows, so only words, icons and dots are drawn (its level = the Words slider).
# KEY is one step away from the backing colour, so the soft edges of letters blend into it cleanly.
# On a Mac there is real window transparency, so the see-through colours are Tk's "systemTransparent".
BACK_BG = "#0c1222"       # rgba(12,18,34)
BG = KEY = "systemTransparent" if MAC else "#0c1223"
CORNER_KEY = "systemTransparent" if MAC else "#ff00fe"   # the backing window's see-through colour
BORDER = "#333845"        # white at 16% over the navy
FIELD = "#242a38"         # white at 10% over the navy: the question box
FG = "#eaf1ff"            # answer text
QUESTION = "#9fb3d9"      # the "You: ..." line
SELECT = "#2e4a80"        # background of selected answer text
HIGHLIGHT = "#8fd0ff"     # bold key terms, the typing caret and the thinking dots
ICON = "#b3bacb"          # mic / speaker (75% white)
DIM = "#6c7690"           # icons that are off, small controls
HINT = "#7d8392"          # placeholder text in the question box (45% white)
HOVER = "#1f2840"         # round highlight behind an icon under the mouse
SEND = "#3b7bf0"
UI_FONT = "Helvetica Neue" if MAC else "Segoe UI Variable Text"
UI_FONT_SEMI = "Helvetica Neue Medium" if MAC else "Segoe UI Variable Text Semibold"
FONT = (UI_FONT, 15 if MAC else 13)      # Mac points are smaller on screen than Windows points
QFONT = (UI_FONT_SEMI, 12 if MAC else 10)


def _mix(a, b, t):
    a = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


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
        wait_text = found.group(1).rstrip(".") if found else None   # the sentence's own full stop is not part of it
    else:
        wait_text = f"{wait:.0f}s" if wait < 120 else f"{wait / 60:.0f} min"
    if "per day" in text:
        return "Groq's free daily limit is used up. It resets " + (f"in about {wait_text}." if wait_text else "later today.")
    return "Groq limit hit (too many questions too fast). Wait " + (wait_text or "a few seconds") + " and ask again."


OPENROUTER_KEYS_URL = "https://openrouter.ai/keys"


def limit_message(e) -> str:
    """What to show when Groq's free limit is reached and there is no backup key: wait, or add one."""
    first = rate_limit_message(e)
    return (first + "\n\nOr add a free OpenRouter key. Kairo then switches to it by itself whenever "
            "Groq says wait, so you can keep going. Your question is still in the box: press Enter to ask again.\n")


def window_title(app) -> str:
    return desktop.app_title(app)


class Overlay:
    def __init__(self):
        self.events = queue.Queue()  # messages from other threads to the UI
        self.session = None          # current ChatSession, or None when closed
        self.speak_on = False  # read answers aloud (off until you switch it on)
        self.recording = False
        self.recorder, self.speaker = Recorder(), Speaker(CONFIG.get("tts_voice", "en-US-AvaNeural"), CONFIG.get("tts_rate", "+0%"), CONFIG.get("tts_local_voice", ""))
        # Each fresh launch the bar opens small (just the question box) and grows upwards as the answer
        # comes in, up to a limit. If you drag its top or bottom edge, that height stays (user_height)
        # until Kairo is closed; it is not saved, so the next launch starts small again.
        self.width, self.user_height = DEFAULT_W, None
        self.left, self.bottom = None, None        # None = default spot (bottom centre)
        try:
            saved = json.loads(LAYOUT_FILE.read_text(encoding="utf-8"))
            self.width = saved["width"]   # an old saved "height" is ignored: each launch opens small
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
        self.look_text = ""     # "Looking at: ..." shown on the top line
        self.voice_fed = None   # sentences of the current answer already sent to the voice (None = not speaking)
        # With read-aloud on, the first word waits for the voice to start, so the voice begins speaking
        # the moment the first word appears (config: sync_text_to_voice). The text then types at its normal speed.
        self.voice_sync, self.voice_playing, self.voice_deadline = False, False, 0.0
        self.speaker.on_start = lambda: self.events.put(("voice_start",))
        self.setup = None            # the first-run key window, while it is open
        self.settings = None         # the settings window, while it is open
        self.previous_window = None  # the app you were in, so Esc can give focus back

        self.root = tk.Tk()
        self.root.overrideredirect(True)        # no title bar or borders
        self.root.attributes("-topmost", True)  # always on top
        if MAC:
            self.root.attributes("-transparent", True)    # see-through wherever nothing is drawn
        else:
            self.root.attributes("-transparentcolor", KEY)  # KEY-coloured pixels are see-through (and click-through)
        self.root.configure(bg=BG)
        CONFIG.setdefault("text_opacity", 1.0)
        self.vis = 0.0   # 0 = hidden, 1 = fully shown (multiplied with both sliders)

        # The navy backing window. Clicks that fall through the front window land here.
        self.back = tk.Toplevel(self.root)
        self.back.overrideredirect(True)
        self.back.attributes("-topmost", True)
        if MAC:
            self.back.attributes("-transparent", True)
        else:
            self.back.attributes("-transparentcolor", CORNER_KEY)  # the area outside the rounded corners
        self.back.configure(bg=CORNER_KEY)
        self.back.withdraw()
        self.back_canvas = tk.Canvas(self.back, bg=CORNER_KEY, highlightthickness=0, bd=0, width=1, height=1)
        self.back_canvas.pack(fill="both", expand=True)
        self.back_item = self.back_canvas.create_image(0, 0, anchor="nw")
        self.back_drawn = None              # (width, height, pill box) of the picture now on the backing window
        self.pill_box = (0, 0, 0, 0)        # where the question box is: x, y, width, height
        self.back.bind("<Motion>", self.back_hover)
        self.back.bind("<ButtonPress-1>", self.back_press)
        self.back.bind("<B1-Motion>", self.back_drag)
        self.back.bind("<ButtonRelease-1>", self.back_release)

        # Top line: what you asked ("You: ...") or a short status, and small window controls on the right.
        header = tk.Frame(self.root, bg=BG)
        header.pack(side="top", fill="x", padx=(RADIUS - 4, 14), pady=(12, 0))
        # Windows: settings, minimize, close on the right. Mac: close and minimize on the left (like every
        # Mac window), settings stays on the right.
        mac = sys.platform == "darwin"
        for kind, command in (("close", self.close), ("minimize", self.minimize), ("gear", self.open_settings)):
            side = "left" if mac and kind != "gear" else "right"   # left: packed left-to-right; right: right-to-left
            IconButton(header, kind, command, BG, size=24, color=DIM, hover_color=FG, hover_bg=HOVER).pack(
                side=side, padx=(0, 6) if side == "left" else 1)
        self.status = tk.Label(header, bg=BG, fg=QUESTION, font=QFONT, anchor="w")
        self.status.pack(side="left", fill="x", expand=True)
        # Drag the bar by its top line.
        for widget in (header, self.status):
            widget.config(cursor="fleur")
            widget.bind("<ButtonPress-1>", self.start_drag)
            widget.bind("<B1-Motion>", self.do_drag)
            widget.bind("<ButtonRelease-1>", lambda e: self.save_layout())

        # Three pulsing dots while waiting for the answer.
        self.dots = tk.Canvas(self.root, bg=BG, highlightthickness=0, bd=0, height=26)

        # Answer area (hidden until there is something to show). It sits in a frame whose height is set
        # in pixels, because a Text widget's own height only counts whole lines of the font.
        self.answer_box = tk.Frame(self.root, bg=BG, height=1)
        self.answer_box.pack_propagate(False)
        self.answer = tk.Text(self.answer_box, bg=BG, fg=FG, font=FONT, wrap="word",
                              height=1, bd=0, padx=RADIUS - 4, pady=6, state="disabled",
                              highlightthickness=0, spacing2=5, spacing3=0, cursor="xterm",
                              selectbackground=SELECT, selectforeground=FG, inactiveselectbackground=SELECT)
        self.answer.pack(fill="both", expand=True)
        self.line_px = tkfont.Font(font=FONT).metrics("linespace") + 5   # + spacing2
        self.md = MarkdownWriter(self.answer, size=FONT[1], bold_color=HIGHLIGHT)  # **bold**, bullets, ``` text diagrams
        self.answer.tag_configure("you", font=(UI_FONT_SEMI, 13 if MAC else 11), foreground=QUESTION, spacing3=4)
        self.answer.tag_configure("gap", spacing1=14)   # space between one answer and the next question
        self.answer.tag_configure("caret", background=HIGHLIGHT)   # the block cursor while the answer streams in
        # A clickable link in the answer. It has its own background because see-through pixels can't be clicked.
        self.answer.tag_configure("link", foreground=HIGHLIGHT, background="#1a2742", underline=True)
        self.answer.tag_bind("link", "<Enter>", lambda e: self.answer.config(cursor="hand2"))
        self.answer.tag_bind("link", "<Leave>", lambda e: self.answer.config(cursor="xterm"))
        self.answer.tag_bind("link", "<ButtonRelease-1>", lambda e: self.get_backup_key())
        # Scrolling. The answer's background is see-through, and see-through pixels don't receive the mouse,
        # so the wheel is caught on BOTH windows of the bar (anywhere over it) and smoothly scrolls the answer.
        # Shift + wheel scrolls wide diagrams sideways.
        self.follow = True          # keep showing the newest line while the answer streams in
        self.scroll_anim, self.scroll_pending = 0, 0.0
        for window in (self.root, self.back, self.answer):   # the answer itself too, to replace Tk's jumpy default
            window.bind("<MouseWheel>", self.on_wheel)
        # Selecting and copying the answer. Its see-through background lets clicks fall through to the
        # backing window, so a drag is handled the same way on both windows (see sel_press). Dragging past
        # the top or bottom edge scrolls the answer so you can select more than fits.
        self.selecting, self.sel_anchor, self.sel_scroll, self.sel_last = False, None, 0, (0, 0)
        self.answer.bind("<ButtonPress-1>", self.sel_press)
        self.answer.bind("<B1-Motion>", self.sel_motion)
        self.answer.bind("<ButtonRelease-1>", self.sel_release)
        for clicks, unit in (("<Double-Button-1>", "word"), ("<Triple-Button-1>", "line")):   # a word, a whole line
            self.answer.bind(clicks, lambda e, u=unit: self.sel_word(e, u))
            self.back.bind(clicks, lambda e, u=unit: self.sel_word(e, u) if self.in_answer(e) else None)
        self.copy_menu = tk.Menu(self.root, tearoff=0, bg="#1a2234", fg=FG, activebackground=SEND,
                                 activeforeground="#ffffff", disabledforeground=DIM, bd=1, relief="flat")
        self.copy_menu.add_command(label="Copy", command=self.copy_selection)
        self.copy_menu.add_command(label="Copy all", command=self.copy_all)
        self.answer.bind("<Button-3>", self.copy_popup)
        self.back.bind("<Button-3>", lambda e: self.copy_popup(e) if self.in_answer(e) else None)
        self.root.bind("<Control-c>", self.on_copy_key)
        self.root.bind("<Control-C>", self.on_copy_key)
        if MAC:
            self.root.bind("<Command-c>", self.on_copy_key)   # Cmd+C, the Mac way
        # A slim scroll bar on the right edge, shown only when the answer is longer than the box.
        self.thumb = tk.Canvas(self.answer_box, bg=BG, highlightthickness=0, bd=0, width=6)
        self.answer.config(yscrollcommand=self.update_thumb)

        # Input row at the bottom: the question box, then mic, speaker and the round send button.
        row = tk.Frame(self.root, bg=BG)
        row.pack(side="bottom", fill="x", padx=(16, 14), pady=(4, 14))
        send = IconButton(row, "send", lambda: self.on_submit(), BG, size=42, disc=SEND)
        send.pack(side="right", padx=(6, 0))
        self.spk_btn = IconButton(row, "speaker_off", lambda: self.toggle_speaker(), BG, size=34, hover_color=FG, hover_bg=HOVER)
        self.spk_btn.pack(side="right", padx=(2, 0))
        self.mic_btn = IconButton(row, "mic", lambda: self.toggle_mic(), BG, size=34, hover_color=FG, hover_bg=HOVER)
        self.mic_btn.pack(side="right", padx=(10, 0))
        self.update_voice_buttons()
        # The question box: a rounded pill that fills the row. Its grey shape is drawn on the backing
        # window (so its edges blend smoothly); this transparent frame only holds the text field.
        self.pill = tk.Frame(row, height=PILL_H, bg=BG)
        self.pill.pack(side="left", fill="x", expand=True)
        self.pill.pack_propagate(False)
        self.entry = tk.Entry(self.pill, bg=BG, fg=FG, insertbackground=KEY, font=FONT,
                              bd=0, relief="flat", highlightthickness=0, insertwidth=2, insertofftime=450, insertontime=650,
                              # keep the same colours when disabled (while waiting for an answer)
                              disabledbackground=BG, disabledforeground=HINT,
                              readonlybackground=BG, selectbackground="#2e4a80", selectforeground=FG)
        self.entry.pack(fill="x", expand=True, padx=PILL_H // 2)
        # Grey hint text inside the empty box ("Ask about your screen…"). Tk entries have no placeholder of their own.
        self.hint = tk.Label(self.pill, bg=BG, fg=HINT, font=FONT, cursor="xterm")
        self.hint.bind("<ButtonPress-1>", lambda e: (self.focus(), self.show_caret(True)))
        # The box has keyboard focus as soon as the bar opens (you can type straight away), but the
        # blinking cursor only appears once you click in it.
        self.entry.bind("<ButtonPress-1>", lambda e: self.show_caret(True), add="+")
        self.entry.bind("<Key>", lambda e: self.root.after_idle(self.update_hint))
        # Redraw the backing picture whenever the question box really moves or resizes,
        # and re-fit the answer once Tk knows its real width (line wrapping depends on it).
        for widget in (self.pill, row):   # the row moves down when an answer makes the bar taller
            widget.bind("<Configure>", lambda e: self.root.after_idle(self.sync_pill))
        self.answer.bind("<Configure>", lambda e: self.root.after_idle(self.fit_answer))

        # Invisible strips along every edge and corner, like a normal window frame.
        cursors = desktop.CURSORS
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
        back = CONFIG["opacity"]
        if getattr(self, "answer_shown", False):
            # While an answer is showing, the background gets more solid so slide text behind it
            # can't blend into the words. The question box alone keeps the lighter glass look.
            back = max(back, float(CONFIG.get("answer_opacity", 0.93)))
        self.back.attributes("-alpha", vis * back)

    # ---------- the backing window: clicks on empty parts of the bar land here ----------

    def back_edge(self, event):
        """Which edge/corner the mouse is on ("" = the middle)."""
        w, h, m = self.back.winfo_width(), self.back.winfo_height(), 7
        edge = ("n" if event.y < m else "s" if event.y > h - m else "") + \
               ("w" if event.x < m else "e" if event.x > w - m else "")
        return edge

    def in_pill(self, event):
        x, y, w, h = self.pill_box
        return x <= event.x <= x + w and y <= event.y <= y + h

    def sync_pill(self):
        """Redraw the backing window (rounded bar + question box) if the size or layout changed."""
        self.root.update_idletasks()
        x = y = 0
        widget = self.pill
        while widget is not self.root:   # add up positions inside each parent (window position doesn't matter)
            x, y = x + widget.winfo_x(), y + widget.winfo_y()
            widget = widget.master
        self.pill_box = (x, y, self.pill.winfo_width(), self.pill.winfo_height())
        self.render_back(self.root.winfo_width(), self.root.winfo_height())

    def render_back(self, w, h):
        """Draw the navy rounded bar with its thin light border, and the grey question box, as one picture.

        The bar's outline is drawn without smoothing on purpose: anything outside it becomes fully
        see-through (CORNER_KEY), and a smoothed edge would leave a pink fringe. The question box sits
        on the navy, so it is drawn 4x bigger and shrunk for soft edges.
        """
        if w < 2 or h < 2 or self.back_drawn == (w, h, self.pill_box):
            return
        self.back_drawn = (w, h, self.pill_box)
        if MAC:   # see-through outside the corners, so the edge can be smoothed (drawn 4x, then shrunk)
            big = Image.new("RGBA", (w * 2, h * 2), (0, 0, 0, 0))
            ImageDraw.Draw(big).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), radius=RADIUS * 2, fill=BACK_BG,
                                                  outline=BORDER, width=4)
            img = big.resize((w, h), Image.LANCZOS)
        else:
            img = Image.new("RGB", (w, h), CORNER_KEY)
            ImageDraw.Draw(img).rounded_rectangle((0, 0, w - 1, h - 1), radius=RADIUS, fill=BACK_BG, outline=BORDER, width=2)
        px, py, pw, ph = self.pill_box
        if pw > 4 and ph > 4:
            big = Image.new("RGB", (pw * 4, ph * 4), BACK_BG)
            ImageDraw.Draw(big).rounded_rectangle((0, 0, pw * 4 - 1, ph * 4 - 1), radius=ph * 2, fill=FIELD)
            img.paste(big.resize((pw, ph), Image.LANCZOS), (px, py))
        self.back_image = img
        self.back_photo = ImageTk.PhotoImage(img)
        self.back_canvas.itemconfig(self.back_item, image=self.back_photo)

    def show_caret(self, on):
        # Tk always draws the cursor at least 2 px wide, so "hidden" means drawing it in the
        # see-through colour instead.
        self.entry.config(insertbackground=FG if on else KEY)

    def update_hint(self):
        """Show the grey hint in the question box only while it is empty."""
        if self.entry.get() or self.thinking:
            self.hint.place_forget()
            return
        first = self.session is None or len(self.session.messages) <= 1
        self.hint.config(text="Ask about your screen\u2026" if first else "Ask a follow-up\u2026")
        self.hint.place(x=PILL_H // 2 + 5, rely=0.5, anchor="w")   # a little right, so the blinking cursor stays visible

    def back_hover(self, event):
        if self.in_pill(event) or self.in_answer(event):
            self.back.config(cursor="xterm")
            return
        self.back.config(cursor=desktop.CURSORS[self.back_edge(event)])

    def back_press(self, event):
        if self.in_answer(event):   # between letters of the answer: start selecting text
            self.back_mode = "select"
            self.sel_press(event)
            return
        if self.in_pill(event):   # a click on the question box (between letters): put the text cursor there
            self.back_mode = "pill"
            self.focus()
            # The question box's empty pixels are see-through, so the click arrived here instead of in
            # the text field. Move the cursor to the letter under the mouse, as a normal text box would.
            entry_x = event.x - self.pill_box[0] - self.entry.winfo_x()
            self.entry.icursor(f"@{max(0, entry_x)}")
            self.show_caret(True)
            return
        self.back_mode = self.back_edge(event)
        if self.back_mode:
            self.start_resize(event, self.back_mode)
        else:
            self.start_drag(event)   # empty space: drag the whole bar

    def back_drag(self, event):
        if self.back_mode == "select":
            self.sel_motion(event)
            return
        if self.back_mode == "pill":
            return
        if self.back_mode:
            self.do_resize(event)
        else:
            self.do_drag(event)

    def back_release(self, event):
        if getattr(self, "back_mode", "") == "select":
            self.sel_release(event)
            return
        if getattr(self, "back_mode", "") == "pill":
            return   # focus and cursor were already set on press
        self.end_resize()
        self.save_layout()
        self.stack_back()
        if self.entry.cget("state") == "normal":
            self.focus()

    # ---------- selecting and copying the answer ----------

    def in_answer(self, event):
        """Is the mouse over the answer text area (screen coordinates, so it works from either window)?"""
        a = self.answer
        if not self.answer_box.winfo_ismapped():
            return False
        x, y = event.x_root - a.winfo_rootx(), event.y_root - a.winfo_rooty()
        return 0 <= x < a.winfo_width() and 0 <= y < a.winfo_height()

    def answer_index(self, x_root, y_root):
        """The character under a screen point. Points above or below the box count as its first or last line."""
        a = self.answer
        x = min(max(0, x_root - a.winfo_rootx()), a.winfo_width() - 1)
        y = min(max(0, y_root - a.winfo_rooty()), a.winfo_height() - 1)
        return a.index(f"@{x},{y}")

    def sel_press(self, event):
        a = self.answer
        a.tag_raise("sel")                 # above code-block and bold colours, so a selection always shows
        a.tag_remove("sel", "1.0", "end")
        self.sel_anchor = self.answer_index(event.x_root, event.y_root)
        self.selecting, self.sel_scroll = True, 0
        self.sel_last = (event.x_root, event.y_root)
        self.follow = False                # don't pull the text away while you are selecting
        self.scroll_pending = 0.0
        return "break"

    def sel_word(self, event, unit):
        a = self.answer
        index = self.answer_index(event.x_root, event.y_root)
        if unit == "word":
            start, end = a.index(f"{index} wordstart"), a.index(f"{index} wordend")
        else:
            start, end = a.index(f"{index} linestart"), a.index(f"{index} lineend")
        a.tag_raise("sel")
        a.tag_remove("sel", "1.0", "end")
        a.tag_add("sel", start, end)
        self.sel_anchor, self.selecting = None, False
        return "break"

    def sel_motion(self, event):
        if not self.selecting or self.sel_anchor is None:
            return "break"
        self.sel_last = (event.x_root, event.y_root)
        self.sel_update()
        # Past the top or bottom edge: scroll, faster the further away the mouse is.
        a = self.answer
        top, bottom = a.winfo_rooty(), a.winfo_rooty() + a.winfo_height()
        if event.y_root < top:
            self.sel_scroll = -min(40, 4 + (top - event.y_root) // 2)
        elif event.y_root > bottom:
            self.sel_scroll = min(40, 4 + (event.y_root - bottom) // 2)
        else:
            self.sel_scroll = 0
        if self.sel_scroll and not getattr(self, "sel_scrolling", False):
            self.sel_scrolling = True
            self.sel_autoscroll()
        return "break"

    def sel_update(self):
        a = self.answer
        index = self.answer_index(*self.sel_last)
        start, end = sorted((self.sel_anchor, index), key=lambda i: tuple(map(int, i.split("."))))
        a.tag_remove("sel", "1.0", "end")
        if start != end:
            a.tag_add("sel", start, end)

    def sel_autoscroll(self):
        if not self.selecting or not self.sel_scroll:
            self.sel_scrolling = False
            return
        self.answer.yview_scroll(int(self.sel_scroll), "pixels")
        self.sel_update()
        self.root.after(16, self.sel_autoscroll)

    def sel_release(self, event):
        self.selecting, self.sel_scroll = False, 0
        self.follow = self.answer.yview()[1] >= 0.999
        if self.entry.cget("state") == "normal":
            self.focus()    # typing still goes to the question box; Ctrl+C copies the selected answer text
        return "break"

    def selected_text(self):
        try:
            return self.answer.get("sel.first", "sel.last").replace("\u2002", "")
        except tk.TclError:
            return ""

    def to_clipboard(self, text):
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)

    def copy_selection(self):
        self.to_clipboard(self.selected_text())

    def copy_all(self):
        self.to_clipboard(self.answer.get("1.0", "end-1c").replace("\u2002", "").strip())

    def on_copy_key(self, event):
        if self.entry.selection_present():
            return None              # the question box copied its own selection already
        if self.selected_text():
            self.copy_selection()
            return "break"
        return None

    def copy_popup(self, event):
        has_sel = bool(self.selected_text())
        self.copy_menu.entryconfigure("Copy", state="normal" if has_sel else "disabled")
        self.copy_menu.entryconfigure("Copy all", state="normal" if self.answer.get("1.0", "end-1c").strip() else "disabled")
        try:
            self.copy_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.copy_menu.grab_release()
        return "break"

    def stack_back(self):
        """Keep the backing window directly under the words window, never above it."""
        desktop.keep_below(self.back, self.root)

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
            self.previous_window = desktop.foreground_app()
            if desktop.is_own(self.previous_window):
                self.previous_window = None  # that is our own hidden window, not the app you were using
        title = window_title(self.previous_window) if self.previous_window else ""

        screenshot = ""
        if CONFIG["capture_when"] == "hotkey":
            screenshot = self.capture_now() if was_visible else grab_screen_as_base64(CONFIG["max_image_width"])
        # Nothing is sent yet: a screenshot only goes out together with a question.
        self.session = ChatSession(CONFIG, screenshot)

        self.stop_thinking()
        self.set_answer("")
        self.entry.config(state="normal")
        self.entry.delete(0, "end")
        self.show_caret(False)
        self.update_hint()
        verb = "Captured" if CONFIG["capture_when"] == "hotkey" else "Looking at"
        self.look_text = f"{verb}: " + (title[:70] or "your screen")
        self.status.config(text=self.look_text)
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
        self.previous_window = desktop.foreground_app()
        if desktop.is_own(self.previous_window):
            self.previous_window = None
        self.reset_current(self.target)  # an answer may have finished while the bar was hidden: show it in full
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

    def slide_distance(self):
        return round(60 * self.root.winfo_screenheight() / 1080)   # 60 px on a 1080p screen

    def fade_in(self):
        """Fade in while sliding up (keys work straight away; the animation is only for the eye)."""
        rise = self.slide_distance()
        self.y_offset = rise
        self.set_alpha(0.0)
        self.back.deiconify()
        self.root.deiconify()
        self.round_corners()
        self.place_window()
        self.focus()
        def step(t):
            ease = 1 - (1 - t) ** 3  # starts fast, settles gently
            self.set_alpha(min(1.0, t * 2.2))   # fully visible a bit before the slide settles
            self.y_offset = round(rise * (1 - ease))
            self.place_window()
        self.animate(500, step)

    def fade_out(self):
        """Fade out while sinking down."""
        start, drop = self.vis, self.slide_distance() // 2

        def step(t):
            self.set_alpha(start * (1 - t))
            self.y_offset = round(drop * t * t)
            self.place_window()

        def done():
            self.root.withdraw()
            self.back.withdraw()
            self.y_offset = 0
            if self.previous_window:
                desktop.activate(self.previous_window)  # back to your slides
        self.animate(220, step, done)

    # ---------- voice ----------

    def update_voice_buttons(self):
        self.spk_btn.configure_icon("speaker" if self.speak_on else "speaker_off", ICON if self.speak_on else DIM)
        self.mic_btn.configure_icon(color="#ff6b7a" if self.recording else ICON)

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
        """While waiting for an answer: three dots light up one after another."""
        if not self.thinking:
            return
        if not self.dots.winfo_ismapped():
            # under the chat so far (right below your question)
            self.dots.pack(side="top", fill="x", after=self.answer_box if self.answer_box.winfo_ismapped() else None)
            self.place_window()
        lit = self.think_i % 3
        self.dots.delete("all")
        for i in range(3):
            x, r = RADIUS - 4 + 6 + i * 22, 6
            color = HIGHLIGHT if i <= lit else _mix(HIGHLIGHT, BACK_BG, 0.7)
            self.dots.create_oval(x - r, 13 - r, x + r, 13 + r, fill=color, outline="")
        self.think_i += 1
        self.root.after(150, self.think_tick)

    def stop_thinking(self):
        self.thinking = False
        if self.dots.winfo_ismapped():
            self.dots.pack_forget()
            self.place_window()

    def round_corners(self):
        """Stop Windows 11 from adding its own corners/border to the backing window. Needs the real top-level handle."""
        desktop.prepare_back_window(self.back)

    def work_area(self):
        return desktop.work_area(self.root)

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
        bottom = self.bottom if self.bottom is not None else work.bottom - 28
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
        widget.bind("<ButtonRelease-1>", lambda e: (self.end_resize(), self.save_layout()))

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
        self.width = w
        if edge.strip("ew"):   # top or bottom edge: the height follows the mouse while you drag
            self.user_height = h
        self.left, self.bottom = left, top + h
        self.place_window()

    def end_resize(self):
        """After dragging an edge: lay the answer out in the new size (which stays until Kairo closes)."""
        self.last_lines = -1
        self.fit_answer()

    def default_answer_cap(self):
        """How tall the answer area may grow before it scrolls (until you drag the bar to a size yourself)."""
        # The whole bar stops growing at max_bar_height_percent of the screen's height (31% = about
        # 315 px on a 1080p screen, the size Akshat picked). Drag the top edge to let it grow taller.
        work = self.work_area()
        biggest = (work.bottom - work.top) * float(CONFIG.get("max_bar_height_percent", 31)) / 100
        return max(self.line_px, int(biggest) - MIN_H)

    def save_layout(self):
        try:
            LAYOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAYOUT_FILE.write_text(json.dumps({
                "width": self.width,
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
        desktop.take_focus(self.root, self.entry)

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
        self.show_caret(False)
        self.voice_fed = None
        self.entry.config(state="disabled")
        self.thinking, self.think_i, self.think_q = True, 0, question
        # The top line describes THIS question (it used to keep the last answer's note until the new one finished).
        self.status.config(text=self.look_text if screenshot or not text_only else "Same screen as before, no new screenshot")
        self.start_exchange(question)   # earlier questions and answers stay above
        self.update_hint()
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
            if not load_backup_key():   # no backup: tell them they can wait or add a free OpenRouter key
                self.events.put(("limit", session, question, limit_message(e)))
                return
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
            elif kind == "voice_start":
                self.voice_playing = True
            elif kind == "transcript":
                session, text = data
                if session is self.session:
                    if not text:
                        self.status.config(text="Didn't catch that, try again")
                    else:
                        self.entry.delete(0, "end")
                        self.entry.insert(0, text)
                        self.update_hint()
                        if CONFIG["voice_auto_send"]:
                            self.on_submit()
                        else:
                            self.status.config(text="Check it, then press Enter")
            elif kind == "transcript_error":
                session, message = data
                if session is self.session:
                    self.status.config(text="Mic error: " + message[:60])
            elif kind == "limit":
                session, question, message = data
                if session is self.session:
                    self.show_limit(question, message)
            elif kind == "answer":
                session, question, answer = data
                latest_partial = None  # the final answer replaces any partial text
                if session is self.session:
                    self.stop_thinking()  # ignore answers for a chat that was closed
                    self.final = True
                    self.type_answer(answer)
                    if self.speak_on and not answer.startswith("Error:"):
                        self.speak_partial(answer, final=True)
                    elif self.voice_fed is not None:
                        self.speaker.stop()
                    self.voice_fed = None
                    note = "Backup model \u00b7 " if getattr(session, "used_backup", False) else ""
                    if getattr(session, "text_only_last", False):
                        note += "No new screenshot \u00b7 "
                    self.status.config(text=note.rstrip(" \u00b7") or self.look_text)
                    self.entry.config(state="normal")
                    self.update_hint()
                    self.entry.focus_force()
        if latest_partial and latest_partial[0] is self.session and latest_partial[1]:
            self.type_answer(latest_partial[1])
            self.speak_partial(latest_partial[1])
        self.root.after(15, self.poll_events)

    def show_limit(self, question, message):
        """Groq's free limit is reached and there is no backup key: explain, and offer a free OpenRouter key."""
        self.stop_thinking()
        if self.voice_fed is not None:
            self.speaker.stop()
            self.voice_fed = None
        self.status.config(text="Limit reached")
        self.reset_current(message)
        self.answer.config(state="normal")
        self.answer.insert("end-1c", " Get a free OpenRouter key (openrouter.ai/keys) → ", ("link",))
        self.answer.config(state="disabled")
        self.last_lines = 0
        self.fit_answer()
        self.entry.config(state="normal")
        self.entry.delete(0, "end")
        self.entry.insert(0, question)   # ready to send again once you have waited or added a key
        self.update_hint()
        self.entry.focus_force()

    def get_backup_key(self):
        """Open OpenRouter's keys page and Kairo's "paste your OpenRouter key" window side by side."""
        webbrowser.open(OPENROUTER_KEYS_URL)
        if self.setup is not None and self.setup.alive():
            self.setup.show("backup_key")
        self.open_setup("backup_key")

    def speak_partial(self, text, final=False):
        """Read the answer aloud while it is still arriving: each sentence is spoken as soon as it is
        complete, instead of waiting for the whole answer."""
        if not self.speak_on:
            return
        sentences = speech_chunks(speech_text(text), final)   # a short first piece, then sentences
        if self.voice_fed is None:
            if not sentences and not final:
                return
            self.speaker.start_stream()
            self.voice_fed = 0
        for sentence in sentences[self.voice_fed:]:
            self.speaker.feed(sentence)
        self.voice_fed = max(self.voice_fed, len(sentences))
        if final:
            self.speaker.end_stream()

    # ---------- answer text (typewriter effect) ----------

    def start_exchange(self, question):
        """Add "You: question" under the chat so far; the new answer will stream in below it."""
        self.caret_off()
        self.md.flush()
        self.answer.config(state="normal")
        first = self.answer.compare("end-1c", "==", "1.0")
        if not first:
            self.answer.insert("end-1c", "\n")
        self.answer.insert("end-1c", "You: " + question + "\n", ("you",) if first else ("you", "gap"))
        self.answer.mark_set("current_answer", "end-1c")
        self.answer.mark_gravity("current_answer", "left")
        self.answer.config(state="disabled")
        self.md.reset()
        self.target, self.shown, self.final = "", 0, False
        self.voice_sync = self.speak_on and bool(CONFIG.get("sync_text_to_voice", True))
        self.voice_playing, self.voice_deadline = False, time.monotonic() + 6   # give up waiting for the voice after 6 s
        self.follow, self.scroll_pending = True, 0.0
        self.fit_answer()
        self.answer.see("end")

    def reset_current(self, text=""):
        """Replace only the newest answer (earlier ones stay)."""
        self.answer.config(state="normal")
        start = "current_answer" if "current_answer" in self.answer.mark_names() else "1.0"
        self.answer.delete(start, "end-1c")
        self.answer.config(state="disabled")
        self.md.reset()
        self.target, self.shown = text, len(text)
        self.md.write(text)
        if text:
            self.md.flush()
        self.last_lines = 0
        self.fit_answer()
        if self.follow:
            self.answer.see("end")

    def caret_off(self):
        ranges = self.answer.tag_ranges("caret")
        if ranges:
            self.answer.config(state="normal")
            self.answer.delete(ranges[0], ranges[-1])
            self.answer.config(state="disabled")

    def caret_on(self):
        if not self.answer.tag_ranges("caret"):
            self.answer.config(state="normal")
            self.answer.insert("end-1c", "\u2002", ("caret",))
            self.answer.config(state="disabled")

    def on_wheel(self, event):
        if not self.answer_box.winfo_ismapped():
            return "break"
        if event.state & 0x1:   # Shift held: sideways, for wide diagrams
            self.answer.xview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"
        top, bottom = self.answer.yview()
        if bottom - top >= 1.0:
            return "break"      # everything already fits
        # 3 lines per wheel notch (touchpads send smaller steps). Notches add up and are eased out
        # over a few frames, so scrolling glides instead of jumping a whole line at a time.
        self.scroll_pending += -event.delta / 120 * 3 * self.line_px
        if not self.scroll_anim:
            self.scroll_anim = 1
            self.scroll_tick()
        return "break"

    def scroll_tick(self):
        move = round(self.scroll_pending * 0.35) or (1 if self.scroll_pending > 0.5 else -1 if self.scroll_pending < -0.5 else 0)
        if move == 0:
            self.scroll_pending, self.scroll_anim = 0.0, 0
            self.follow = self.answer.yview()[1] >= 0.999   # back at the end: follow new text again
            return
        before = self.answer.yview()
        self.answer.yview_scroll(move, "pixels")
        self.scroll_pending -= move
        if self.answer.yview() == before:   # hit the top or the bottom
            self.scroll_pending = 0.0
        self.follow = self.answer.yview()[1] >= 0.999
        self.root.after(12, self.scroll_tick)

    def update_thumb(self, first, last):
        """Draw the slim scroll bar (hidden when the whole answer fits)."""
        first, last = float(first), float(last)
        if last - first >= 0.999:
            self.thumb.place_forget()
            return
        h = self.answer_box.winfo_height()
        self.thumb.place(relx=1.0, x=-10, y=6, width=6, height=max(10, h - 12))
        self.thumb.delete("all")
        track = max(10, h - 12)
        y0, y1 = first * track, max(first * track + 16, last * track)
        self.thumb.create_line(3, y0 + 3, 3, y1 - 3, fill=DIM, width=4, capstyle="round")

    def set_answer(self, text):
        """Show text immediately, replacing whatever was there. Also resets the typewriter."""
        self.follow, self.scroll_pending = True, 0.0
        self.target, self.shown = text, len(text)
        self.final = bool(text)  # an empty reset is not a finished answer
        self.answer.config(state="normal")
        self.answer.delete("1.0", "end")
        self.answer.mark_unset("current_answer")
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
            self.reset_current("")  # the text changed under us (e.g. hidden reasoning removed): restart this answer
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
                self.caret_off()
                self.md.flush()
            return
        synced = self.voice_sync and self.speak_on
        if synced and not self.voice_playing and time.monotonic() < self.voice_deadline:
            self.root.after(30, self.type_tick)   # the voice has not started yet: hold the words back
            return
        step = min(4, max(1, backlog // 40))  # 1 letter per tick normally; a little faster if far behind
        new = self.target[self.shown:self.shown + step]
        self.shown += step
        self.caret_off()
        self.md.write(new)
        self.caret_on()
        if self.follow:   # only while you haven't scrolled up to read something
            self.answer.see("end")
        self.fit_answer()
        self.root.after(14, self.type_tick)  # about 70 letters per second

    def fit_answer(self):
        """Show/hide the answer area and size the window to fit it (the bottom edge stays put)."""
        if self.answer.compare("end-1c", "==", "1.0"):   # nothing in the chat yet
            if self.answer_box.winfo_ismapped():
                self.answer_box.pack_forget()
                self.answer_shown = False
                self.set_alpha(getattr(self, "vis", 1.0))
            self.last_lines = 0
            if self.root.state() != "withdrawn":
                self.place_window()
            return
        if not self.answer_box.winfo_ismapped():
            self.answer_box.config(height=self.line_px)
            self.answer_box.pack(side="top", fill="both", expand=True)
            self.answer_shown = True
            self.set_alpha(getattr(self, "vis", 1.0))
            self.place_window()
            self.root.update_idletasks()
        # Real pixel height of the text so far (from the top of the first line to the top of the
        # empty line Tk always keeps at the end, so wrapped-line gaps are included exactly).
        pixels = self.answer.count("1.0", "end", "ypixels")[0] or 0
        height = min(max(pixels, self.line_px), self.default_answer_cap()) + 2 * int(self.answer.cget("pady"))
        if height != self.last_lines:  # re-layout only when the height changes
            self.last_lines = height
            # Once you have dragged the bar to a height, the answer just fills it (and scrolls).
            self.answer_box.config(height=1 if self.user_height else height)
            self.place_window()

MENU = [   # (label, event) for the tray icon on Windows and the menu bar on a Mac
    ("Ask about my screen", "hotkey"), ("Settings", "settings"), ("Change API key", "setup"),
    ("Backup key (OpenRouter)", "backup_setup"), ("Remove saved API key", "remove_key"),
]


def start_mac_menu(overlay):
    """Mac: no tray icon (it would fight Tk for the main thread); the same items go in the menu bar
    under "Kairo", and Cmd+Q quits."""
    bar = tk.Menu(overlay.root)
    app = tk.Menu(bar, name="apple", tearoff=0)
    for label, event in MENU:
        app.add_command(label=label, command=lambda ev=event: overlay.events.put((ev,)))
    bar.add_cascade(menu=app)
    overlay.root.config(menu=bar)
    overlay.root.createcommand("tk::mac::Quit", lambda: overlay.events.put(("quit",)))
    overlay.root.createcommand("tk::mac::ReopenApplication", lambda: overlay.events.put(("hotkey",)))  # Dock icon click
    overlay.root.createcommand("tk::mac::ShowPreferences", lambda: overlay.events.put(("settings",)))


def start_tray(overlay):
    """Tray icon (bottom-right of the taskbar) so there is a way to quit without a console."""
    import pystray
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
    wake = desktop.claim_single_instance()
    if wake is None:
        return   # the running copy was told to come forward
    overlay = Overlay()
    desktop.start_watch(wake, lambda: overlay.events.put(("hotkey",)))
    listen(CONFIG["hotkey"], lambda: overlay.events.put(("hotkey",)))
    tray = None
    if MAC:
        start_mac_menu(overlay)
    else:
        tray = start_tray(overlay)
        # One-time hint so launching never feels like "nothing happened".
        overlay.root.after(1200, lambda: tray.notify(f"Press {CONFIG['hotkey']} to ask about your screen.", "Kairo is ready"))
    if not load_key():
        overlay.events.put(("hotkey",))  # no key yet: open the key window straight away
    try:
        overlay.root.mainloop()
    finally:
        if tray:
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
            desktop.error_box(str(e) or "Kairo crashed.")
