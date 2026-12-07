"""Global hotkey: fires from any app.

Windows: Windows' own RegisterHotKey (Windows owns the shortcut, and the keypress is not passed on
to the app underneath).
Mac: a listen-only keyboard tap (Quartz). macOS asks once for "Input Monitoring" permission. It
matches the physical key code, so it never has to ask macOS for the keyboard layout from a
background thread (that is what crashes some hotkey libraries on newer macOS).
"""
import sys
import threading

if sys.platform == "win32":
    import ctypes
    import ctypes.wintypes
    user32 = ctypes.windll.user32
MODIFIERS = {"ctrl": 0x2, "alt": 0x1, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000  # holding the keys down fires once, not repeatedly
WM_HOTKEY = 0x0312


def parse(hotkey: str):
    """'ctrl+alt+k' -> (modifier flags, virtual key code)."""
    *mods, key = hotkey.lower().replace(" ", "").split("+")
    flags = MOD_NOREPEAT
    for m in mods:
        flags |= MODIFIERS[m]
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())              # letters and digits use their ASCII code
    elif key == "space":
        vk = 0x20
    elif key.startswith("f") and key[1:].isdigit():
        vk = 0x70 + int(key[1:]) - 1       # F1 = 0x70
    else:
        raise ValueError(f"Unsupported hotkey key: {key}")
    return flags, vk


def listen(hotkey: str, callback) -> None:
    """Call callback() (on a background thread) every time the hotkey is pressed."""
    if sys.platform == "darwin":
        listen_mac(hotkey, callback)
        return
    flags, vk = parse(hotkey)
    ready = threading.Event()
    error = []

    def loop():
        # The hotkey belongs to the thread that registers it, so register and
        # wait for messages on the same thread.
        if not user32.RegisterHotKey(None, 1, flags, vk):
            error.append(f"Could not register {hotkey}. Another app is probably using it; "
                         "change \"hotkey\" in config.json.")
        ready.set()
        if error:
            return
        msg = ctypes.wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == WM_HOTKEY:
                callback()

    threading.Thread(target=loop, daemon=True).start()
    ready.wait()
    if error:
        raise SystemExit(error[0])


# ---------- Mac ----------

# macOS key codes (physical keys on a US layout), from Apple's Events.h.
MAC_KEYS = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
    "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
    "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40,
    "n": 45, "m": 46, "space": 49,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
    "f10": 109, "f11": 103, "f12": 111,
}
MAC_MODS = {"shift": 0x20000, "ctrl": 0x40000, "alt": 0x80000, "option": 0x80000, "cmd": 0x100000,
            "command": 0x100000, "win": 0x100000}   # "win" in a Windows-style hotkey means Cmd on a Mac
MAC_ALL_MODS = 0x20000 | 0x40000 | 0x80000 | 0x100000


def parse_mac(hotkey: str):
    """'ctrl+alt+k' -> (modifier flags, key code)."""
    *mods, key = hotkey.lower().replace(" ", "").split("+")
    if key not in MAC_KEYS:
        raise ValueError(f"Unsupported hotkey key: {key}")
    flags = 0
    for m in mods:
        flags |= MAC_MODS[m]
    return flags, MAC_KEYS[key]


def listen_mac(hotkey: str, callback) -> None:
    import Quartz

    flags, code = parse_mac(hotkey)
    ready = threading.Event()
    error = []

    def on_event(proxy, kind, event, refcon):
        if kind == Quartz.kCGEventKeyDown:
            pressed = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            repeat = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat)
            mods = Quartz.CGEventGetFlags(event) & MAC_ALL_MODS
            if pressed == code and mods == flags and not repeat:
                callback()
        elif kind in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            Quartz.CGEventTapEnable(tap_box[0], True)   # macOS switched the tap off: switch it back on
        return event

    tap_box = []

    def loop():
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionListenOnly,
                                      Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown), on_event, None)
        if tap is None:
            error.append("Kairo needs permission to see the hotkey. Open System Settings > Privacy & Security > "
                         "Input Monitoring, switch Kairo on, then start Kairo again.")
            ready.set()
            return
        tap_box.append(tap)
        source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), source, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        ready.set()
        Quartz.CFRunLoopRun()

    threading.Thread(target=loop, daemon=True).start()
    ready.wait()
    if error:
        raise SystemExit(error[0])
