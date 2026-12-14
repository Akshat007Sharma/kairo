"""Turns LaTeX that a model slips into its answer into plain readable text, as the answer streams in.

The bar shows plain text, so "$$ f = \\frac{1}{T} $$" would appear as raw symbols. This turns it into
"f = 1 / T". Code blocks and `inline code` are left alone (a $ or \\ in code is real code).
While the answer is still arriving, an unfinished piece (like "\\fra" or "$f_{cl") is held back until
it is complete, so text that is already on screen never has to change.
"""
import re

SYMBOLS = {
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥",
    "ne": "≠", "neq": "≠", "approx": "≈", "sim": "~", "equiv": "≡", "propto": "∝", "infty": "∞", "partial": "∂",
    "to": "→", "rightarrow": "→", "Rightarrow": "⇒", "leftarrow": "←", "leftrightarrow": "↔", "implies": "⇒",
    "sum": "Σ", "prod": "Π", "int": "∫", "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆", "cup": "∪",
    "cap": "∩", "forall": "∀", "exists": "∃", "neg": "¬", "land": "∧", "lor": "∨", "oplus": "⊕", "deg": "°",
    "circ": "°", "ldots": "...", "cdots": "...", "dots": "...", "quad": "  ", "qquad": "   ", "degree": "°",
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "theta": "θ",
    "lambda": "λ", "mu": "μ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "varphi": "φ",
    "omega": "ω", "eta": "η", "kappa": "κ", "nu": "ν", "xi": "ξ", "chi": "χ", "psi": "ψ", "zeta": "ζ",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Omega": "Ω",
    "Psi": "Ψ", "%": "%", "$": "$", "&": "&", "_": "_", "{": "{", "}": "}", "#": "#",
    "left": "", "right": "", "displaystyle": "", ",": " ", ";": " ", "!": "", " ": " ",
}
GREEK = {k for k, v in SYMBOLS.items() if len(v) == 1 and "\u0370" <= v <= "\u03ff"}
SUPER = str.maketrans("0123456789+-n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ")
WRAPPERS = r"text|mathrm|mathbf|mathit|textbf|textit|operatorname|mbox|boldsymbol|mathsf|texttt|bm"
G = r"\{([^{}]*)\}"   # one {group} with no braces inside


def _maybe_paren(s: str) -> str:
    s = s.strip()
    return f"({s})" if re.search(r"[\s+\-×·/]", s) else s


def _math(m: str) -> str:
    """Convert one piece of LaTeX math to plain text."""
    for _ in range(6):   # inner groups first, so nested \frac{\text{a}}{b} works
        before = m
        m = re.sub(rf"\\(?:{WRAPPERS})\s*{G}", r"\1", m)
        m = re.sub(rf"\\[dt]?frac\s*{G}\s*{G}", lambda x: f"{_maybe_paren(x.group(1))} / {_maybe_paren(x.group(2))}", m)
        m = re.sub(rf"\\sqrt\s*{G}", lambda x: f"√{_maybe_paren(x.group(1))}", m)
        m = re.sub(rf"\^{G}", lambda x: x.group(1).translate(SUPER) if re.fullmatch(r"[0-9+\-n]+", x.group(1)) else f"^({x.group(1)})", m)
        m = re.sub(rf"_{G}", lambda x: "_" + x.group(1) if len(x.group(1)) > 1 else x.group(1), m)
        if m == before:
            break
    m = re.sub(r"\^([0-9n])", lambda x: x.group(1).translate(SUPER), m)
    m = re.sub(r"\\([A-Za-z]+) (?=[A-Za-z])", lambda x: SYMBOLS[x.group(1)] if x.group(1) in GREEK else x.group(0), m)  # \Delta t -> Δt
    m = re.sub(r"\\([A-Za-z]+|[%$&_{}#,;! ])", lambda x: SYMBOLS.get(x.group(1), x.group(1)), m)
    m = m.replace("{", "").replace("}", "")
    return re.sub(r"[ \t]{2,}", " ", m)


def _hold_point(text: str) -> int:
    """Where an unfinished LaTeX piece starts at the end of streaming text (len(text) if none)."""
    cut = len(text)
    while True:   # cutting can expose another unfinished piece (\frac{1}{\te -> \frac{1}), so repeat
        new = _hold_once(text[:cut])
        if new == cut:
            return cut
        cut = new


def _hold_once(text: str) -> int:
    """Where an unfinished LaTeX piece starts at the end of streaming text (len(text) if none)."""
    cut = len(text)
    depth, opened = 0, []
    for i, ch in enumerate(text):
        if ch == "{":
            opened.append(i)
        elif ch == "}" and opened:
            opened.pop()
    if opened:   # an unclosed { : hold back from the command or _ ^ in front of it
        start = opened[0]
        m = re.search(r"(\\[A-Za-z]+\s*|[_^])$", text[:start])
        cut = min(cut, m.start() if m else start)
    m = re.search(r"\\[A-Za-z]*$", text)              # a command name still being written
    if m:
        cut = min(cut, m.start())
    m = re.search(r"\\[dt]?frac\s*\{[^{}]*\}\s*$", text)   # \frac{a} still waiting for {b}
    if m:
        cut = min(cut, m.start())
    tokens = [m for m in re.finditer(r"\$\$|\$", text[:cut])]
    doubles = [m for m in tokens if m.group() == "$$"]
    singles = [m for m in tokens if m.group() == "$"]
    if len(doubles) % 2:                 # an opened $$ display formula, not closed yet
        cut = doubles[-1].start()
    elif len(singles) % 2:               # an opened $math$, not closed yet (but don't wait forever on "$5")
        last = singles[-1].start()
        if len(text) - last <= 120 and "\n" not in text[last:]:
            cut = last
    for opener, closer in (("\\(", "\\)"), ("\\[", "\\]")):   # \( ... \) and \[ ... \] not closed yet
        i = text.rfind(opener, 0, cut)
        if i >= 0 and closer not in text[i:]:
            cut = i
    return cut


def _prose(text: str) -> str:
    text = re.sub(r"\$\$(.+?)\$\$", lambda x: _math(x.group(1)).strip(), text, flags=re.DOTALL)
    text = re.sub(r"\\\[(.+?)\\\]", lambda x: _math(x.group(1)).strip(), text, flags=re.DOTALL)
    text = re.sub(r"\\\((.+?)\\\)", lambda x: _math(x.group(1)).strip(), text)
    text = re.sub(r"(?<![\\$\w])\$(?=\S)([^$\n]+?)(?<=\S)\$(?!\d)", lambda x: _math(x.group(1)), text)  # $x$, not $5 and $10
    if "\\" in text:   # LaTeX written without $ signs
        text = re.sub(r"\\(?:[dt]?frac|sqrt|text|mathrm|mathbf|times|cdot|div|le|ge|neq|approx|pm|Delta|delta|"
                      r"alpha|beta|gamma|theta|lambda|mu|pi|sigma|tau|omega|infty|rightarrow|to)\b(?:\s*\{(?:[^{}]|\{[^{}]*\})*\}){0,2}",
                      lambda x: _math(x.group(0)), text)
    return text


def plain_math(text: str, final: bool = True) -> str:
    parts = re.split(r"(```.*?(?:```|\Z)|`[^`\n]*`)", text, flags=re.DOTALL)   # keep code untouched
    out = []
    for i, part in enumerate(parts):
        if i % 2 or not part:
            out.append(part)
            continue
        last = i == len(parts) - 1
        if last and not final:
            hold = _hold_point(part)
            out.append(_prose(part[:hold]))
        else:
            out.append(_prose(part))
    return "".join(out)
