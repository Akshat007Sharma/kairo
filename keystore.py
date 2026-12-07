"""Where the API keys live, encrypted.

Order: GROQ_API_KEY environment variable, then an encrypted file in the Kairo folder inside %APPDATA%.
That folder is outside the project (and outside OneDrive), so a key can never end up in git or a cloud sync.

The files are encrypted with Windows' Data Protection API (DPAPI): only the same Windows user on the
same PC can decrypt them. Copying the file to another PC or reading it from another account gives
nothing useful. (A program already running as you could still ask Windows to decrypt it; no local
storage can stop that.) Old plain-text key files from earlier versions are encrypted on first use.

On a Mac there is no DPAPI, so the key is a plain file in ~/Library/Application Support/Kairo that only
your Mac user can read (folder 700, file 600). It never leaves the Mac.
"""
import ctypes
import ctypes.wintypes
import os
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
if WINDOWS:
    FOLDER = Path(os.environ.get("APPDATA", Path.home())) / "Kairo"
else:   # macOS (and anything else): the user's own Application Support folder
    FOLDER = Path.home() / "Library" / "Application Support" / "Kairo"
KEY_FILE = FOLDER / "groq_key.dat"
BACKUP_KEY_FILE = FOLDER / "openrouter_key.dat"
_OLD_FILES = {KEY_FILE: FOLDER / "groq_key.txt", BACKUP_KEY_FILE: FOLDER / "openrouter_key.txt"}
_ENTROPY = b"Kairo key v1"   # not a secret: it just stops other apps' DPAPI blobs being mixed up with ours


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _Blob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _run(func, data: bytes) -> bytes:
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    out = _Blob()
    ok = func(ctypes.byref(_blob(data)), None, ctypes.byref(_blob(_ENTROPY)), None, None,
              0x1,   # CRYPTPROTECT_UI_FORBIDDEN: never show a Windows prompt
              ctypes.byref(out))
    if not ok:
        raise OSError("Windows could not encrypt or decrypt the saved key")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _encrypt(text: str) -> bytes:
    if not WINDOWS:
        return text.encode("utf-8")
    return _run(ctypes.windll.crypt32.CryptProtectData, text.encode("utf-8"))


def _decrypt(data: bytes) -> str:
    if not WINDOWS:
        return data.decode("utf-8")
    return _run(ctypes.windll.crypt32.CryptUnprotectData, data).decode("utf-8")


def _read(path: Path) -> str:
    old = _OLD_FILES[path]
    if not path.exists() and old.exists():     # move a plain-text key from an older version over, once
        _write(path, old.read_text(encoding="utf-8"))
        old.unlink(missing_ok=True)
    if not path.exists():
        return ""
    try:
        return _decrypt(path.read_bytes()).strip()
    except (OSError, UnicodeDecodeError):
        return ""   # unreadable (e.g. copied from another PC): treated as no key, so setup asks again


def _write(path: Path, key: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        path.write_bytes(_encrypt(key.strip()))
        return
    os.chmod(path.parent, 0o700)                                   # only you can open the folder
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # created private, never readable by others
    with os.fdopen(fd, "wb") as f:
        f.write(_encrypt(key.strip()))
    os.chmod(path, 0o600)


def load_key() -> str:
    return os.environ.get("GROQ_API_KEY", "").strip() or _read(KEY_FILE)


def save_key(key: str) -> None:
    _write(KEY_FILE, key)


def key_source() -> str:
    """Where the key in use comes from: 'env', 'file' or '' (none)."""
    if os.environ.get("GROQ_API_KEY", "").strip():
        return "env"
    return "file" if _read(KEY_FILE) else ""


def delete_key() -> None:
    """Forget the saved key (the files only; an environment variable is not touched)."""
    KEY_FILE.unlink(missing_ok=True)
    _OLD_FILES[KEY_FILE].unlink(missing_ok=True)


# ---- optional backup key (OpenRouter), used only when Groq says "wait" ----

def load_backup_key() -> str:
    return os.environ.get("OPENROUTER_API_KEY", "").strip() or _read(BACKUP_KEY_FILE)


def save_backup_key(key: str) -> None:
    _write(BACKUP_KEY_FILE, key)


def delete_backup_key() -> None:
    BACKUP_KEY_FILE.unlink(missing_ok=True)
    _OLD_FILES[BACKUP_KEY_FILE].unlink(missing_ok=True)
