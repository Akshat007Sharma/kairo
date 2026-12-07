"""Everything Kairo needs from the operating system, for Windows and for Mac, behind one set of names.

kairo.py only calls these functions, so it doesn't care which system it runs on.
Windows uses its own DLLs through ctypes. Mac uses AppKit through pyobjc.

The Mac half could not be tried on a real Mac while it was written: see MAC_TESTING.md.
"""
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

MAC = sys.platform == "darwin"
WINDOWS = sys.platform == "win32"

if WINDOWS:
    import ctypes
    import ctypes.wintypes
    user32 = ctypes.windll.user32

# Tk cursor names that exist everywhere (Windows-only names like size_nw_se crash on a Mac).
CURSORS = ({"n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
            "nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw", "": "fleur"}
           if WINDOWS else
           {"n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
            "nw": "sizing", "se": "sizing", "ne": "sizing", "sw": "sizing", "": "fleur"})


def setup_process():
    """Windows: report real pixel sizes, so the bar isn't blurry on scaled screens. Mac: nothing needed."""
    if WINDOWS:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


# ---------- the app you were in before Kairo opened ----------

def foreground_app():
    """Whatever has the keyboard right now: a window handle on Windows, an app object on Mac."""
    if WINDOWS:
        return user32.GetForegroundWindow()
    if MAC:
        try:
            from AppKit import NSWorkspace
            return NSWorkspace.sharedWorkspace().frontmostApplication()
        except Exception:
            return None
    return None


def is_own(app) -> bool:
    """True if that window/app is Kairo itself (then there is nothing to go back to)."""
    if not app:
        return True
    if WINDOWS:
        owner = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(app, ctypes.byref(owner))
        return owner.value == os.getpid()
    try:
        return int(app.processIdentifier()) == os.getpid()
    except Exception:
        return True


def app_title(app) -> str:
    """Window title on Windows ("Lecture 5.pdf - Adobe Acrobat"). App name on a Mac ("Preview"):
    reading other apps' window titles on a Mac needs extra permission, the app name doesn't."""
    if not app:
        return ""
    if WINDOWS:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(app, buf, 256)
        return buf.value
    try:
        return str(app.localizedName() or "")
    except Exception:
        return ""


def activate(app):
    """Give the keyboard back to that window/app (Esc: back to your slides)."""
    if not app:
        return
    if WINDOWS:
        user32.SetForegroundWindow(app)
        return
    try:
        from AppKit import NSApplicationActivateIgnoringOtherApps
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
    except Exception:
        pass


# ---------- Kairo's own windows ----------

def take_focus(tk_window, widget):
    """Pull keyboard focus to the bar without a click."""
    if WINDOWS:
        # Windows blocks background apps from stealing focus; attaching to the foreground window's
        # input thread for a moment is the standard way around that.
        hwnd = user32.GetParent(tk_window.winfo_id())
        fg_thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
        our_thread = ctypes.windll.kernel32.GetCurrentThreadId()
        user32.AttachThreadInput(our_thread, fg_thread, True)
        user32.SetForegroundWindow(hwnd)
        user32.AttachThreadInput(our_thread, fg_thread, False)
    elif MAC:
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        tk_window.lift()
    widget.focus_force()


def keep_below(back, front):
    """Keep the backing window directly under the words window, never above it."""
    if WINDOWS:
        f = user32.GetParent(front.winfo_id())
        b = user32.GetParent(back.winfo_id())
        user32.SetWindowPos(b, f, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # NOSIZE | NOMOVE | NOACTIVATE
    else:
        back.lift()
        front.lift()


def prepare_back_window(back):
    """Windows 11: no system corners on the backing window, and clicking it never steals focus."""
    if not WINDOWS:
        return
    hwnd = user32.GetParent(back.winfo_id())
    corner = ctypes.c_int(1)  # DWMWCP_DONOTROUND: the bar draws its own, rounder corners
    ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | 0x08000000)   # WS_EX_NOACTIVATE


def work_area(tk_window):
    """The screen minus the taskbar (Windows) or the menu bar and Dock (Mac), in Tk's coordinates."""
    if WINDOWS:
        r = ctypes.wintypes.RECT()
        user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
        return SimpleNamespace(left=r.left, top=r.top, right=r.right, bottom=r.bottom)
    sw, sh = tk_window.winfo_screenwidth(), tk_window.winfo_screenheight()
    if MAC:
        try:
            from AppKit import NSScreen
            full, vis = NSScreen.mainScreen().frame(), NSScreen.mainScreen().visibleFrame()
            # Cocoa counts y from the bottom of the screen, Tk from the top.
            top = int(full.size.height - (vis.origin.y + vis.size.height))
            return SimpleNamespace(left=int(vis.origin.x), top=top,
                                   right=int(vis.origin.x + vis.size.width), bottom=top + int(vis.size.height))
        except Exception:
            pass
    return SimpleNamespace(left=0, top=25, right=sw, bottom=sh - 80)


def error_box(message: str):
    """A plain error popup when Kairo crashes (it has no console window)."""
    if WINDOWS:
        ctypes.windll.user32.MessageBoxW(None, message, "Kairo", 0x10)
    elif MAC:
        safe = message.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(["osascript", "-e", f'display alert "Kairo" message "{safe}" as critical'], check=False)


# ---------- only one Kairo at a time ----------

def claim_single_instance(name="Kairo"):
    """Returns a wake-up handle for the first copy, or None if another copy is running
    (that copy has then been told to come forward)."""
    if WINDOWS:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateEventW.restype = k32.CreateMutexW.restype = ctypes.wintypes.HANDLE
        event = k32.CreateEventW(None, False, False, "Local\\" + name + "-wake")   # auto-reset: one wake per launch
        mutex = k32.CreateMutexW(None, False, "Local\\" + name + "-running")
        if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS
            k32.SetEvent(event)
            return None
        claim_single_instance.keep = mutex   # held until Kairo exits
        return event
    # Mac (and others): a private Unix socket in the user's folder. If someone answers, Kairo is
    # already running: tell it to come forward. Otherwise take the socket over.
    import socket
    from keystore import FOLDER
    FOLDER.mkdir(parents=True, exist_ok=True)
    path = str(FOLDER / f"{name.lower()}.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(path)
            s.sendall(b"wake")
        return None
    except OSError:
        pass
    try:
        os.unlink(path)          # left over from a Kairo that crashed
    except OSError:
        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    os.chmod(path, 0o600)
    server.listen(4)
    return server


def watch_for_relaunch(handle, on_wake):
    """Background thread: call on_wake() each time Kairo is launched again."""
    if WINDOWS:
        k32 = ctypes.windll.kernel32
        while True:
            if k32.WaitForSingleObject(handle, 0xFFFFFFFF) == 0:
                on_wake()
    else:
        while True:
            try:
                conn, _ = handle.accept()
                conn.close()
                on_wake()
            except OSError:
                return


def start_watch(handle, on_wake):
    threading.Thread(target=watch_for_relaunch, args=(handle, on_wake), daemon=True).start()
