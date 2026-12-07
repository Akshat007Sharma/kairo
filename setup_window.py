"""First-run window: asks for the Groq API key, with a slideshow that shows how to get one.

It is a normal window (not the always-on-top bar), so it can be minimized while you
open the browser to get the key. Nothing is sent anywhere except one tiny check of the key
with Groq, when you press "Save and start".
"""
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
import webbrowser
from pathlib import Path

import groq
import httpx
from PIL import Image, ImageDraw, ImageFilter, ImageTk
from groq import Groq

from keystore import delete_backup_key, load_backup_key, save_backup_key, save_key

BG, FG, DIM, ACCENT, GOOD, BAD = "#2a2a2e", "#ececec", "#9a9a9f", "#3c3c42", "#7bd88f", "#ff8a8a"
BLUE = "#5b8def"
if sys.platform == "darwin":   # Mac fonts, a bit bigger (Mac points look smaller than Windows points)
    TITLE = ("Helvetica Neue Medium", 22)
    BODY = ("Helvetica Neue", 14)
    BOLD = ("Helvetica Neue Medium", 14)
    SMALL = ("Helvetica Neue", 12)
    MONO = ("Menlo", 13)
else:
    TITLE = ("Segoe UI Variable Display Semibold", 18)
    BODY = ("Segoe UI Variable Text", 11)
    BOLD = ("Segoe UI Variable Text Semibold", 11)
    SMALL = ("Segoe UI Variable Text", 9)
    MONO = ("Cascadia Mono", 10)

W, H = 520, 330          # width of the slideshow area, base height of the window
VIEW_H = 320             # height of the sliding area
ART_H = 150              # height of the picture on each slide
CONSOLE_URL = "https://console.groq.com/keys"
MAC = sys.platform == "darwin"
MAC_GUIDE = True       # everyone gets the big 7-slide Groq key guide (mac_guide.py); the Slideshow below is the fallback
PLACE = "this Mac" if MAC else "this PC"
GUIDE_DIR = Path(__file__).parent / "guide"   # drop slide1.png ... slide5.png here to use real screenshots


def check_key(key: str):
    """Ask Groq a tiny question (list models) to see if the key works. Returns (ok, message)."""
    try:
        Groq(api_key=key, max_retries=0, timeout=10).models.list()
        return True, ""
    except groq.AuthenticationError:
        hint = "" if key.startswith("gsk_") else " Groq keys start with gsk_."
        return False, "Groq didn't accept that key. Check that you copied all of it." + hint
    except groq.APIConnectionError:
        return False, "Can't reach Groq. Check your internet and try again."
    except Exception as e:  # noqa: BLE001
        return False, "Couldn't check the key: " + str(e)[:80]


def check_backup_key(key: str):
    """Check an OpenRouter key with its 'key info' request. Returns (ok, message)."""
    try:
        r = httpx.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"}, timeout=10)
    except httpx.HTTPError:
        return False, "Can't reach OpenRouter. Check your internet and try again."
    if r.status_code == 200:
        return True, ""
    if r.status_code in (401, 403):
        hint = "" if key.startswith("sk-or-") else " OpenRouter keys start with sk-or-."
        return False, "OpenRouter didn't accept that key. Check that you copied all of it." + hint
    return False, f"Couldn't check the key (error {r.status_code})."


def _mix(c1, c2, t):
    """Colour t of the way from c1 to c2 (both like '#rrggbb')."""
    a = [int(c1[k:k + 2], 16) for k in (1, 3, 5)]
    b = [int(c2[k:k + 2], 16) for k in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


class RoundButton(tk.Canvas):
    """A rounded button that floats up with a soft shadow on hover, and presses back down on click."""
    RADIUS, PAD_X, HEIGHT, LIFT = 12, 22, 38, 6

    def __init__(self, parent, text, command, primary=False):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0, cursor="hand2")
        self.command, self.text = command, text
        self.base, self.hover = (BLUE, "#7aa2f7") if primary else (ACCENT, "#4d4d56")
        self.press = _mix(self.base, "#000000", 0.18)
        self.text_color = "white" if primary else FG
        self.color, self.rise, self.anim_id = self.base, 0.0, 0   # rise: 0 = resting, 1 = fully floated
        self.font = tkfont.Font(font=BOLD)
        self.bind("<Enter>", lambda e: self.animate_to(self.hover, 1.0))
        self.bind("<Leave>", lambda e: self.animate_to(self.base, 0.0))
        self.bind("<ButtonPress-1>", lambda e: self.animate_to(self.press, 0.0, steps=3))
        self.bind("<ButtonRelease-1>", self.released)
        self.redraw()

    def redraw(self):
        w, h, r, lift = self.font.measure(self.text) + 2 * self.PAD_X, self.HEIGHT, self.RADIUS, self.LIFT
        super().config(width=w, height=h + lift)
        self.delete("all")
        top = round(lift * (1 - self.rise))        # floating up = the button moves toward the top
        layer = Image.new("RGBA", (w, h + lift), (0, 0, 0, 0))
        if self.rise > 0.02:                        # soft shadow under a floating button
            shadow = Image.new("RGBA", (w, h + lift), (0, 0, 0, 0))
            ImageDraw.Draw(shadow).rounded_rectangle((4, lift - 1, w - 5, lift + h - 4), radius=r, fill=(0, 0, 0, round(150 * self.rise)))
            layer = Image.alpha_composite(layer, shadow.filter(ImageFilter.GaussianBlur(4)))
        scale = 4  # draw big, then shrink: smooth, anti-aliased corners
        big = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
        ImageDraw.Draw(big).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1), radius=r * scale, fill=self.color)
        layer.alpha_composite(big.resize((w, h), Image.LANCZOS), (0, top))
        self.image = ImageTk.PhotoImage(layer)  # keep a reference
        self.create_image(0, 0, image=self.image, anchor="nw")
        self.create_text(w / 2, top + h / 2, text=self.text, fill=self.text_color, font=BOLD)

    def animate_to(self, color, rise, steps=8):
        self.anim_id += 1
        mine, c0, r0 = self.anim_id, self.color, self.rise
        def step(k):
            if mine != self.anim_id:
                return
            t = 1 - (1 - k / steps) ** 3            # ease-out: quick start, soft landing
            self.color, self.rise = _mix(c0, color, t), r0 + (rise - r0) * t
            self.redraw()
            if k < steps:
                self.after(16, lambda: step(k + 1))
        step(1)

    def released(self, event):
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.animate_to(self.hover if inside else self.base, 1.0 if inside else 0.0)
        if inside:
            self.command()

    def config(self, **kw):  # lets the code change the label or colour later, like a Label
        if "text" in kw:
            self.text = kw.pop("text")
        if "fg" in kw:
            self.text_color = kw.pop("fg")
        if kw:
            super().config(**kw)
        self.redraw()

    configure = config


def button(parent, text, command, primary=False):
    return RoundButton(parent, text, command, primary)


# ---------- the little pictures on each slide (drawn, because Groq's site needs a login to photograph) ----------

def _browser_bar(c, url, highlight=True):
    c.create_rectangle(60, 20, 460, 60, fill="#1d1d21", outline=ACCENT)
    c.create_oval(74, 33, 88, 47, fill="#ff5f57", outline="")
    c.create_oval(94, 33, 108, 47, fill="#febc2e", outline="")
    c.create_oval(114, 33, 128, 47, fill="#28c840", outline="")
    c.create_rectangle(140, 28, 448, 52, fill=ACCENT, outline=BLUE if highlight else ACCENT, width=2)
    c.create_text(152, 40, text=url, anchor="w", fill=FG, font=MONO)


def art_open_site(c):
    _browser_bar(c, "console.groq.com")
    c.create_rectangle(60, 70, 460, 140, fill="#232327", outline=ACCENT)
    c.create_text(260, 92, text="Sign up or log in", fill=FG, font=BOLD)
    c.create_rectangle(200, 106, 320, 128, fill=BLUE, outline="")
    c.create_text(260, 117, text="Continue", fill="white", font=SMALL)


def art_keys_page(c):
    _browser_bar(c, "console.groq.com/keys")
    c.create_rectangle(60, 70, 150, 140, fill="#232327", outline=ACCENT)
    for i, label in enumerate(("Playground", "API Keys", "Docs")):
        y = 82 + i * 22
        if label == "API Keys":
            c.create_rectangle(64, y - 9, 146, y + 9, fill=BLUE, outline="")
        c.create_text(72, y, text=label, anchor="w", fill="white" if label == "API Keys" else DIM, font=SMALL)
    c.create_rectangle(156, 70, 460, 140, fill="#232327", outline=ACCENT)
    c.create_text(170, 88, text="API Keys", anchor="w", fill=FG, font=BOLD)


def art_create_key(c):
    c.create_rectangle(60, 14, 460, 140, fill="#232327", outline=ACCENT)
    c.create_text(80, 34, text="Create API Key", anchor="w", fill=FG, font=BOLD)
    c.create_rectangle(80, 52, 440, 78, fill="#1d1d21", outline=ACCENT)
    c.create_text(90, 65, text="Name: Kairo", anchor="w", fill=DIM, font=SMALL)
    c.create_rectangle(80, 94, 200, 122, fill=BLUE, outline="")
    c.create_text(140, 108, text="Submit", fill="white", font=BOLD)


def art_copy_key(c, prefix="gsk_"):
    c.create_rectangle(60, 24, 460, 130, fill="#232327", outline=ACCENT)
    c.create_text(80, 46, text="Your new key", anchor="w", fill=FG, font=BOLD)
    c.create_rectangle(80, 62, 360, 90, fill="#1d1d21", outline=GOOD, width=2)
    c.create_text(90, 76, text=prefix + "••••••••••••••••••••", anchor="w", fill=FG, font=MONO)
    c.create_rectangle(372, 62, 440, 90, fill=BLUE, outline="")
    c.create_text(406, 76, text="Copy", fill="white", font=BOLD)
    c.create_text(80, 112, text="Copy it now. You may not be able to see it again.", anchor="w", fill=DIM, font=SMALL)


def art_paste_key(c):
    c.create_rectangle(110, 30, 410, 120, fill="#2a2a2e", outline=ACCENT, width=2)
    c.create_text(130, 52, text="● Kairo", anchor="w", fill=FG, font=BOLD)
    c.create_rectangle(126, 72, 394, 102, fill="#1d1d21", outline=BLUE, width=2)
    c.create_text(136, 87, text="•••••••••••••••••••••", anchor="w", fill=FG, font=MONO)


def art_or_open(c):
    _browser_bar(c, "openrouter.ai")
    c.create_rectangle(60, 70, 460, 140, fill="#232327", outline=ACCENT)
    c.create_text(260, 92, text="Sign up or log in", fill=FG, font=BOLD)
    c.create_rectangle(200, 106, 320, 128, fill=BLUE, outline="")
    c.create_text(260, 117, text="Continue", fill="white", font=SMALL)


def art_or_keys(c):
    _browser_bar(c, "openrouter.ai/keys")
    c.create_rectangle(60, 70, 460, 140, fill="#232327", outline=ACCENT)
    c.create_text(80, 90, text="Keys", anchor="w", fill=FG, font=BOLD)
    c.create_rectangle(80, 104, 200, 128, fill=BLUE, outline="")
    c.create_text(140, 116, text="Create Key", fill="white", font=SMALL)


GROQ_SLIDES = [
    ("1.  Open the Groq website",
     "Click “Open Groq” below, or open console.groq.com in your browser. Sign up or log in. Groq's free plan is enough.",
     art_open_site),
    ("2.  Open the API Keys page",
     "Choose “API Keys” in the menu, or go straight to console.groq.com/keys.",
     art_keys_page),
    ("3.  Create a key",
     "Click “Create API Key”, give it any name (like Kairo) and submit. Button names can differ a little if Groq changes its site.",
     art_create_key),
    ("4.  Copy the key",
     "Click Copy. The key starts with gsk_ and you may not see it again, so copy it right away. Keep it private.",
     art_copy_key),
    ("5.  Paste the key",
     "Press “I have my key”, right-click the box, then click Paste.",
     art_paste_key),
]

OPENROUTER_SLIDES = [
    ("1.  Open OpenRouter",
     "Click “Open OpenRouter” below, or go to openrouter.ai. Sign up or log in. Its free models cost nothing.",
     art_or_open),
    ("2.  Create a key",
     "Open the Keys page (openrouter.ai/keys), click “Create Key”, name it Kairo and confirm. Button names can differ a little if the site changes.",
     art_or_keys),
    ("3.  Copy it and paste it here",
     "Copy the key (it starts with sk-or-), come back to this window, press “I have my key” and paste it. Keep it private.",
     lambda c: art_copy_key(c, "sk-or-")),
]


class Slideshow:
    """A set of slides that glide sideways, with arrows, dots and an 'open website' button."""

    def __init__(self, win, parent, slides, png_prefix, open_label, url, on_close, on_finish, final_text):
        self.win, self.slides, self.on_finish, self.final_text = win, slides, on_finish, final_text
        top = tk.Frame(parent, bg=BG)
        top.pack(fill="x", padx=20, pady=(14, 0))
        tk.Label(top, text="How to get your free key", bg=BG, fg=DIM, font=SMALL).pack(side="left")
        close = tk.Label(top, text="✕  Close guide", bg=BG, fg=DIM, font=SMALL, cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: on_close())
        close.bind("<Enter>", lambda e: close.config(fg=FG))
        close.bind("<Leave>", lambda e: close.config(fg=DIM))

        view = tk.Frame(parent, bg=BG, width=W, height=VIEW_H)   # clips the sliding slides
        view.pack(padx=20, pady=(6, 0))
        view.pack_propagate(False)
        self.frames, self.images = [], []   # keep image references so Tk doesn't discard them
        for i, (title, text, art) in enumerate(slides):
            f = tk.Frame(view, bg=BG)
            png = GUIDE_DIR / f"{png_prefix}{i + 1}.png"
            canvas = tk.Canvas(f, width=W, height=ART_H, bg=BG, highlightthickness=0)
            canvas.pack(pady=(0, 6))
            try:
                if not png.exists():
                    raise tk.TclError
                img = tk.PhotoImage(file=str(png))
                self.images.append(img)
                canvas.create_image(W // 2, ART_H // 2, image=img)
            except tk.TclError:
                art(canvas)
            tk.Label(f, text=title, bg=BG, fg=FG, font=(TITLE[0], TITLE[1] - 4)).pack(anchor="w", padx=40)
            tk.Label(f, text=text, bg=BG, fg=DIM, font=BODY, justify="left", wraplength=W - 80).pack(anchor="w", padx=40, pady=(4, 0))
            self.frames.append(f)

        nav = tk.Frame(parent, bg=BG)
        nav.pack(side="bottom", fill="x", pady=(0, 14), padx=20)
        self.prev_btn = button(nav, "◀", lambda: self.goto(self.index - 1))
        self.prev_btn.pack(side="left")
        self.next_btn = button(nav, "▶", self.next_or_finish, primary=True)
        self.next_btn.pack(side="right")
        mid = tk.Frame(nav, bg=BG)
        mid.pack(expand=True)
        button(mid, open_label, lambda: webbrowser.open(url)).pack(side="left", padx=(0, 14))
        self.dots = tk.Canvas(mid, width=len(slides) * 18, height=14, bg=BG, highlightthickness=0)
        self.dots.pack(side="left")
        self.index, self.pos, self.anim = 0, 0.0, None

    def goto(self, i, animate=True):
        i = max(0, min(len(self.slides) - 1, i))
        self.index = i
        self.anim = (time.monotonic(), self.pos, float(i))
        if not animate:
            self.pos, self.anim = float(i), None
            self.layout()
        else:
            self.tick()
        self.update_nav()

    def tick(self):
        if self.anim is None:
            return
        start, frm, to = self.anim
        t = min(1.0, (time.monotonic() - start) / 0.32)
        self.pos = frm + (to - frm) * (1 - (1 - t) ** 3)   # fast start, gentle stop
        self.layout()
        if t < 1.0:
            self.win.after(12, self.tick)
        else:
            self.anim = None

    def layout(self):
        for i, f in enumerate(self.frames):
            f.place(x=int((i - self.pos) * W), y=0, width=W, height=VIEW_H)

    def update_nav(self):
        last = self.index == len(self.slides) - 1
        self.prev_btn.config(fg=DIM if self.index == 0 else FG)
        self.next_btn.config(text=self.final_text if last else "▶")
        self.dots.delete("all")
        for i in range(len(self.slides)):
            self.dots.create_oval(4 + i * 18, 3, 14 + i * 18, 13, fill=BLUE if i == self.index else ACCENT, outline="")

    def next_or_finish(self):
        if self.index == len(self.slides) - 1:
            self.on_finish()
        else:
            self.goto(self.index + 1)


def key_box(parent):
    """A rounded box with a hidden-text entry inside. Returns (canvas, entry, image)."""
    box = tk.Canvas(parent, width=440, height=48, bg=BG, highlightthickness=0, bd=0)
    big = Image.new("RGBA", (440 * 4, 48 * 4), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, 440 * 4 - 1, 48 * 4 - 1), radius=14 * 4, fill="#1d1d21", outline=ACCENT, width=6)
    image = ImageTk.PhotoImage(big.resize((440, 48), Image.LANCZOS))
    box.create_image(0, 0, image=image, anchor="nw")
    entry = tk.Entry(box, show="•", bg="#1d1d21", fg=FG, insertbackground=FG, bd=0,
                     font=MONO, relief="flat", selectbackground="#555a70", selectforeground=FG)
    box.create_window(220, 24, window=entry, width=400, height=28)
    add_paste_menu(box, entry)
    return box, entry, image


def add_paste_menu(box, entry):
    """Right-click the key box -> Paste (what the guide's last slide shows). Works on the border too."""
    menu = tk.Menu(entry, tearoff=0, bg="#2b2b30", fg=FG, activebackground=ACCENT, activeforeground="#ffffff",
                   disabledforeground="#6c6c75", bd=1, relief="flat")

    def clipboard():
        try:
            return entry.clipboard_get().strip()   # a copied key often comes with a space or line break
        except tk.TclError:
            return ""                              # clipboard empty, or holds a picture

    def paste():
        text = clipboard()
        if not text:
            return
        if entry.selection_present():
            entry.delete("sel.first", "sel.last")
        entry.insert("insert", text)
        entry.focus_set()

    menu.add_command(label="Paste", command=paste)
    menu.add_command(label="Clear", command=lambda: (entry.delete(0, "end"), entry.focus_set()))

    def popup(e):
        entry.focus_set()
        menu.entryconfigure("Paste", state="normal" if clipboard() else "disabled")
        menu.entryconfigure("Clear", state="normal" if entry.get() else "disabled")
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()

    clicks = ["<Button-3>"] + (["<Button-2>", "<Control-Button-1>"] if sys.platform == "darwin" else [])
    for widget in (entry, box):
        for click in clicks:          # Mac: right-click is Button-2 in Tk, and Control-click also counts
            widget.bind(click, popup)
    entry.paste_from_clipboard = paste   # for tests
    entry.paste_menu = menu


def link(parent, text, command):
    lab = tk.Label(parent, text=text, bg=BG, fg=BLUE, font=SMALL, cursor="hand2")
    lab.bind("<Button-1>", lambda e: command())
    return lab


class SetupWindow:
    """Screens: ask / key / guide (Groq key), then optional backup / backup_key / backup_guide (OpenRouter)."""

    def __init__(self, root, on_done, start="ask"):
        self.root, self.on_done = root, on_done
        self.open_bar_after = start in ("ask", "key", "guide")   # first-run flow ends by opening the bar
        self.win = tk.Toplevel(root)
        self.win.title("Kairo setup")
        self.win.configure(bg=BG)
        self.win.resizable(False, False)
        try:
            self.win.iconbitmap(str(Path(__file__).parent / "kairo_logo_blue.ico"))
        except tk.TclError:
            pass
        width, height = W + 40, H + 150
        x = (self.win.winfo_screenwidth() - width) // 2
        y = max(20, (self.win.winfo_screenheight() - height) // 3)
        self.win.geometry(f"{width}x{height}+{x}+{y}")
        self.win.attributes("-topmost", True)                  # appear in front once...
        self.win.after(400, lambda: self.win.attributes("-topmost", False))  # ...then act like a normal window
        self.results = queue.Queue()
        self.checking = False
        self.current = start
        self.mac_guide = None

        self.screens = {name: tk.Frame(self.win, bg=BG)
                        for name in ("ask", "key", "guide", "backup", "backup_key", "backup_guide")}
        self.build_ask(self.screens["ask"])
        self.entry, self.key_status, self.save_btn = self.build_key(
            self.screens["key"], "Paste your Groq API key", "Save and start", "ask",
            ("I don't have a key. Show me how", "guide"), "groq")
        self.guide = Slideshow(self.win, self.screens["guide"], GROQ_SLIDES, "slide", "Open Groq", CONSOLE_URL,
                               lambda: self.show("key"), lambda: self.show("key"), "I have my key")
        self.build_backup(self.screens["backup"])
        self.b_entry, self.b_status, self.b_save = self.build_key(
            self.screens["backup_key"], "Paste your OpenRouter key", "Save backup key", "backup",
            ("Show me how to get one", "backup_guide"), "openrouter")
        self.b_guide = Slideshow(self.win, self.screens["backup_guide"], OPENROUTER_SLIDES, "or_slide", "Open OpenRouter",
                                 "https://openrouter.ai/keys", lambda: self.show("backup_key"),
                                 lambda: self.show("backup_key"), "I have my key")
        self.show(start)
        self.win.after(50, self.poll)

    # ---------- screens ----------

    def show(self, name):
        if name == "guide" and MAC_GUIDE:   # opens in its own bigger window; this one stays where it was
            if self.mac_guide and self.mac_guide.alive():
                self.mac_guide.win.lift()
                self.mac_guide.win.focus_force()
            else:
                from mac_guide import MacGuide
                self.mac_guide = MacGuide(self.win, lambda: self.show("key"))
            return
        self.current = name
        for other, frame in self.screens.items():   # only one screen is placed at a time
            if other != name:
                frame.place_forget()
        self.screens[name].place(x=0, y=0, relwidth=1, relheight=1)
        if name == "key":
            self.key_status.config(text="")
            self.entry.focus_set()
        elif name == "backup_key":
            self.b_status.config(text="")
            self.b_entry.focus_set()
        elif name == "guide":
            self.guide.goto(0, animate=False)
        elif name == "backup_guide":
            self.b_guide.goto(0, animate=False)

    def build_ask(self, f):
        tk.Label(f, text="Welcome to Kairo", bg=BG, fg=FG, font=TITLE).pack(pady=(46, 8))
        tk.Label(f, text="Kairo answers using a free Groq API key.\nDo you have one?", bg=BG, fg=FG,
                 font=BODY, justify="center").pack()
        row = tk.Frame(f, bg=BG)
        row.pack(pady=30)
        button(row, "Yes, I have a key", lambda: self.show("key"), primary=True).pack(side="left", padx=8)
        button(row, "No, show me how", lambda: self.show("guide")).pack(side="left", padx=8)
        tk.Label(f, text="Each question you ask sends a screenshot of your screen to Groq, using your key.\n"
                         "Nothing is captured until you ask. Close anything private (passwords, chats,\n"
                         "bank pages) before you press Enter. " + ("Your key is saved only on this Mac, in your user folder." if MAC else
                                          "Your key is saved encrypted, on this PC only."), bg=BG, fg=DIM, font=SMALL, justify="center").pack(side="bottom", pady=20)

    def build_key(self, f, title, save_text, back_to, help_link, provider):
        tk.Label(f, text=title, bg=BG, fg=FG, font=TITLE).pack(pady=(46, 8))
        tk.Label(f, text=f"It is saved only on {PLACE}, in your user folder.", bg=BG, fg=DIM, font=BODY).pack()
        box, entry, image = key_box(f)
        box.pack(pady=24)
        self.box_images = getattr(self, "box_images", []) + [image]
        entry.bind("<Return>", lambda e: self.submit(provider))
        status = tk.Label(f, text="", bg=BG, fg=DIM, font=BODY, wraplength=W - 20)
        status.pack()
        row = tk.Frame(f, bg=BG)
        row.pack(pady=18)
        button(row, "Back", lambda: self.show(back_to)).pack(side="left", padx=8)
        save = button(row, save_text, lambda: self.submit(provider), primary=True)
        save.pack(side="left", padx=8)
        text, target = help_link
        link(f, text, lambda: self.show(target)).pack(side="bottom", pady=20)
        if provider == "openrouter":
            link(f, "Remove my saved backup key", self.remove_backup).pack(side="bottom")
        return entry, status, save

    def build_backup(self, f):
        tk.Label(f, text="Optional: a backup key", bg=BG, fg=FG, font=TITLE).pack(pady=(46, 8))
        tk.Label(f, text="Groq's free plan has limits. If you hit one, Kairo can\nswitch to a free OpenRouter model instead of making you wait.",
                 bg=BG, fg=FG, font=BODY, justify="center").pack()
        row = tk.Frame(f, bg=BG)
        row.pack(pady=30)
        button(row, "Skip", self.finish).pack(side="left", padx=8)
        button(row, "Add a backup key", lambda: self.show("backup_key"), primary=True).pack(side="left", padx=8)
        tk.Label(f, text="Backup answers come from a weaker model, and OpenRouter's free models have their own daily limit. "
                         "Questions sent to the backup go to OpenRouter and the free model's provider.",
                 bg=BG, fg=DIM, font=SMALL, justify="center", wraplength=W - 10).pack(side="bottom", pady=20)

    # ---------- saving keys ----------

    def submit(self, provider):
        entry, status = (self.entry, self.key_status) if provider == "groq" else (self.b_entry, self.b_status)
        key = entry.get().strip().strip('"').strip("'")
        if self.checking:
            return
        if not key:
            status.config(text="Paste your key first.", fg=BAD)
            return
        self.checking = True
        status.config(text="Checking the key…", fg=DIM)
        check = check_key if provider == "groq" else check_backup_key
        threading.Thread(target=lambda: self.results.put((provider, key, *check(key))), daemon=True).start()

    def poll(self):
        try:
            provider, key, ok, message = self.results.get_nowait()
        except queue.Empty:
            if self.win.winfo_exists():
                self.win.after(50, self.poll)
            return
        self.checking = False
        status = self.key_status if provider == "groq" else self.b_status
        if ok:
            if provider == "groq":
                save_key(key)
                if load_backup_key():
                    self.finish()   # a backup key is already saved, nothing more to ask
                    return
                self.show("backup")
            else:
                save_backup_key(key)
                self.finish()
                return
        else:
            status.config(text=message, fg=BAD)
        if self.win.winfo_exists():
            self.win.after(50, self.poll)

    def remove_backup(self):
        delete_backup_key()
        self.b_status.config(text="Backup key removed.", fg=GOOD)
        self.b_entry.delete(0, "end")

    def finish(self):
        self.win.destroy()
        if self.open_bar_after:
            self.on_done()

    # ---------- window ----------

    def alive(self):
        return self.win.winfo_exists()

    def bring_forward(self):
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
