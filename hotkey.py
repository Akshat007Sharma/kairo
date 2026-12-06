"""Global hotkey using Windows' own RegisterHotKey.

Windows owns the shortcut: it fires from any app, and the keypress is not
passed on to the app underneath.
"""
import ctypes
import ctypes.wintypes
import threading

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
