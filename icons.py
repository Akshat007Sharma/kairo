"""Small smooth line icons for the bar (gear, mic, speaker, close...), drawn with Pillow.

Each icon is drawn 4x bigger and shrunk, which gives clean anti-aliased edges that
Tkinter's own canvas shapes and emoji fonts can't. Images are cached per state.
"""
import math
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

SS = 4          # supersampling factor
GRID = 24.0     # icons are designed on a 24 x 24 grid


def _mix(a, b, t):
    a = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def draw_icon(kind, size, color):
    """Return a transparent RGBA image of the icon. `color` is "#rrggbb"."""
    k = size * SS / GRID
    img = Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = max(1, round(1.9 * k))

    def pt(x, y):
        return (x * k, y * k)

    def line(points, width=w):
        pts = [pt(*p) for p in points]
        d.line(pts, fill=color, width=width, joint="curve")
        for p in (pts[0], pts[-1]):   # round caps
            r = width / 2
            d.ellipse((p[0] - r, p[1] - r, p[0] + r, p[1] + r), fill=color)

    def ring(cx, cy, r, width=w):
        d.ellipse(((cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k), outline=color, width=width)

    def arc(cx, cy, r, start, end, width=w):
        d.arc(((cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k), start, end, fill=color, width=width)
        for a in (start, end):
            x, y = cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
            rr = width / 2
            d.ellipse((x * k - rr, y * k - rr, x * k + rr, y * k + rr), fill=color)

    if kind == "close":
        line([(6.5, 6.5), (17.5, 17.5)])
        line([(17.5, 6.5), (6.5, 17.5)])
    elif kind == "minimize":
        line([(6, 12), (18, 12)])
    elif kind == "gear":                          # a cog outline: 8 flat-topped teeth around a ring
        pts = []
        for i in range(8):
            c = i * 45
            for ang, r in ((c - 22.5 + 4, 7.0), (c - 9, 7.4), (c - 7, 10.0), (c + 7, 10.0), (c + 9, 7.4), (c + 22.5 - 4, 7.0)):
                pts.append(pt(12 + r * math.cos(math.radians(ang)), 12 + r * math.sin(math.radians(ang))))
        d.line(pts + [pts[0], pts[1]], fill=color, width=round(1.7 * k), joint="curve")
        ring(12, 12, 3.0, round(1.7 * k))
    elif kind == "mic":
        d.rounded_rectangle(pt(8.8, 3) + pt(15.2, 14.2), radius=3.2 * k, outline=color, width=w)
        arc(12, 11, 6.4, 20, 160)                 # the U-shaped cradle under the capsule
        line([(12, 17.4), (12, 21)])
        line([(8.6, 21), (15.4, 21)])
    elif kind in ("speaker", "speaker_off"):
        body = [pt(4, 9.5), pt(8, 9.5), pt(12.5, 5.5), pt(12.5, 18.5), pt(8, 14.5), pt(4, 14.5)]
        d.polygon(body, outline=color, fill=None, width=w)
        d.line(body + [body[0]], fill=color, width=w, joint="curve")
        if kind == "speaker":
            arc(12.5, 12, 4.6, -48, 48)
            arc(12.5, 12, 8.0, -48, 48)
        else:
            line([(16.2, 9.5), (21, 14.5)])
            line([(21, 9.5), (16.2, 14.5)])
    elif kind == "send":                          # an up arrow, drawn thick on a coloured disc
        line([(12, 18), (12, 6.5)], round(2.3 * k))
        line([(6.8, 11.5), (12, 6.3), (17.2, 11.5)], round(2.3 * k))
    return img.resize((size, size), Image.LANCZOS)


class IconButton(tk.Canvas):
    """A clickable icon. A soft round highlight fades in when the mouse is over it.

    Set `disc` to a colour to draw a filled circle behind the icon (used for the send button).
    """

    def __init__(self, parent, kind, command, bg, size=30, color="#9a9a9f", hover_color="#ececec",
                 hover_bg="#3c3c42", disc=None, tip=None):
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.kind, self.command, self.size = kind, command, size
        self.base_bg, self.color, self.hover_color = bg, color, hover_color
        self.solid_bg = bg if bg.startswith("#") else "#0c1222"   # a real colour for hover fades
        self.hover_bg, self.disc = hover_bg, disc
        self.level = 0.0            # 0 = idle, 1 = hovered
        self.anim = 0
        self.cache = {}
        self.image_id = None
        self.draw()
        self.bind("<Enter>", lambda e: self.fade(1.0))
        self.bind("<Leave>", lambda e: self.fade(0.0))
        self.bind("<ButtonRelease-1>", self.clicked)

    def clicked(self, event):
        if 0 <= event.x <= self.size and 0 <= event.y <= self.size:
            self.command()

    def configure_icon(self, kind=None, color=None):
        if kind is not None:
            self.kind = kind
        if color is not None:
            self.color = color
        self.draw()

    def fade(self, target):
        self.anim += 1
        mine, start = self.anim, self.level

        def step(i):
            if mine != self.anim:
                return
            t = i / 5
            self.level = start + (target - start) * (1 - (1 - t) ** 2)
            self.draw()
            if i < 5:
                self.after(16, lambda: step(i + 1))
        step(1)

    def draw(self):
        s = self.size
        if self.disc:
            back = _mix(self.disc, "#ffffff", 0.18 * self.level)
            icon_color = "#ffffff"
        else:
            back = _mix(self.solid_bg, self.hover_bg, self.level)
            icon_color = _mix(self.color, self.hover_color, self.level)
        key = (self.kind, icon_color, back)
        if key not in self.cache:
            big = Image.new("RGBA", (s * SS, s * SS), (0, 0, 0, 0))
            if back != self.solid_bg or self.disc:
                ImageDraw.Draw(big).ellipse((0, 0, s * SS - 1, s * SS - 1), fill=back)
            big = big.resize((s, s), Image.LANCZOS)
            inset = round(s * 0.2) if self.disc else round(s * 0.1)
            icon = draw_icon(self.kind, s - 2 * inset, icon_color)
            big.alpha_composite(icon, (inset, inset))
            # On a Mac the bar's background is truly see-through ("systemTransparent"): keep the icon's
            # own transparency then, instead of flattening it onto a colour.
            base = Image.new("RGBA", (s, s), self.base_bg if self.base_bg.startswith("#") else (0, 0, 0, 0))
            base.alpha_composite(big)
            if len(self.cache) > 64:
                self.cache.clear()
            self.cache[key] = ImageTk.PhotoImage(base)
        self.photo = self.cache[key]
        self.delete("all")
        self.create_image(0, 0, image=self.photo, anchor="nw")
