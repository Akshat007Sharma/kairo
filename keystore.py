"""Where the Groq API key lives.

Order: GROQ_API_KEY environment variable, then a file in the Kairo folder inside %APPDATA%.
That folder is outside the project (and outside OneDrive), so the key can
never end up in git or in a cloud sync.
"""
import os
from pathlib import Path

KEY_FILE = Path(os.environ.get("APPDATA", Path.home())) / "Kairo" / "groq_key.txt"


def load_key() -> str:
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key and KEY_FILE.exists():
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    return key


def save_key(key: str) -> None:
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(key.strip(), encoding="utf-8")


def key_source() -> str:
    """Where the key in use comes from: 'env', 'file' or '' (none)."""
    if os.environ.get("GROQ_API_KEY", "").strip():
        return "env"
    return "file" if KEY_FILE.exists() and KEY_FILE.read_text(encoding="utf-8").strip() else ""


def delete_key() -> None:
    """Forget the saved key (the file only; an environment variable is not touched)."""
    KEY_FILE.unlink(missing_ok=True)


# ---- optional backup key (OpenRouter), used only when Groq says "wait" ----
BACKUP_KEY_FILE = KEY_FILE.parent / "openrouter_key.txt"


def load_backup_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key and BACKUP_KEY_FILE.exists():
        key = BACKUP_KEY_FILE.read_text(encoding="utf-8").strip()
    return key


def save_backup_key(key: str) -> None:
    BACKUP_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    BACKUP_KEY_FILE.write_text(key.strip(), encoding="utf-8")


def delete_backup_key() -> None:
    BACKUP_KEY_FILE.unlink(missing_ok=True)
