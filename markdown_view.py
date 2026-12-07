"""Draws a small subset of Markdown into a Tk Text widget, as the text streams in.

Supported: ``` code blocks (monospace, used for text diagrams), `inline code`,
**bold**, # headings (shown bold) and "- " / "* " bullets. Everything else is plain text.

It works on text that arrives in pieces: write() can be called many times, and
anything that could be the start of a marker (like a lone "*") waits for the next piece.
"""
import tkinter.font as tkfont

BODY = "Segoe UI Variable Text"


class MarkdownWriter:
    def __init__(self, widget, size=12, bold_color=None, code_bg="#141b2e", inline_bg="#26304a"):
        self.w = widget
        families = set(tkfont.families(widget))
        mono = "Cascadia Mono" if "Cascadia Mono" in families else "Consolas"
        widget.tag_configure("bold", font=(BODY, size, "bold"), foreground=bold_color or "")
        widget.tag_configure("head", font=(BODY, size + 1, "bold"), foreground=bold_color or "", spacing1=4)
        widget.tag_configure("inline", font=(mono, size - 1), background=inline_bg)
        widget.tag_configure("codeblock", font=(mono, size - 1), background=code_bg, foreground="#dfe3ff",
                             lmargin1=14, lmargin2=14, wrap="none", spacing2=0, spacing3=0)
        self.reset()

    def reset(self):
        self.code = self.inline = self.bold = self.heading = False
        self.line_start = True
        self.pending = ""

    def tags(self):
        if self.code:
            return ("codeblock",)
        if self.heading:
            return ("head",)
        if self.inline:
            return ("inline",)
        if self.bold:
            return ("bold",)
        return ()

    def write(self, text):
        buf, n, i = self.pending + text, 0, 0
        self.pending = ""
        n = len(buf)
        out = []  # (character, tags)

        def put(chars):
            for ch in chars:
                out.append((ch, self.tags()))

        while i < n:
            c = buf[i]
            rest = buf[i:]
            if self.line_start:
                if "```".startswith(rest) or rest.startswith("```"):
                    if len(rest) < 3 or "\n" not in rest:
                        self.pending = rest  # wait for the end of the fence line
                        break
                    self.code = not self.code
                    i += rest.index("\n") + 1
                    continue
                if not self.code:
                    if c == "#":
                        j = i
                        while j < n and buf[j] == "#":
                            j += 1
                        if j >= n:
                            self.pending = rest
                            break
                        if buf[j] == " " and j - i <= 6:
                            self.heading, self.line_start = True, False
                            i = j + 1
                            continue
                    if c in "-*":
                        if len(rest) < 2:
                            self.pending = rest
                            break
                        if rest[1] == " ":
                            put("• ")
                            self.line_start = False
                            i += 2
                            continue
            if not self.code:
                if c == "*":
                    if len(rest) < 2:
                        self.pending = rest
                        break
                    if rest[1] == "*":
                        self.bold = not self.bold
                        i += 2
                        continue
                if c == "`":
                    self.inline = not self.inline
                    i += 1
                    continue
            put(c)
            if c == "\n":
                self.line_start, self.heading, self.inline = True, False, False
            else:
                self.line_start = False
            i += 1

        # insert in runs that share the same tags
        self.w.config(state="normal")
        k = 0
        while k < len(out):
            tags, j = out[k][1], k
            while j < len(out) and out[j][1] == tags:
                j += 1
            self.w.insert("end", "".join(ch for ch, _ in out[k:j]), tags)
            k = j
        self.w.config(state="disabled")

    def flush(self):
        """No more text is coming: show any held-back characters as plain text."""
        if self.pending:
            self.w.config(state="normal")
            self.w.insert("end", self.pending)
            self.w.config(state="disabled")
            self.pending = ""
