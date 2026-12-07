"""Screen capture. The screenshot only ever lives in memory, never on disk."""
import base64
import io

import mss
from PIL import Image

_recent = []   # the last two full-size screenshots (in memory only), so OCR can read the sharp original


def full_image(shot_b64: str):
    """The full-size picture a base64 screenshot was made from, if it is one of the last two taken."""
    for b64, img in _recent:
        if b64 == shot_b64:
            return img
    return None


def grab_screen_as_base64(max_width: int) -> str:
    """Screenshot the primary monitor and return it as a base64 JPEG string."""
    with mss.MSS() as sct:
        shot = sct.grab(sct.monitors[1])  # monitors[0] is "all screens combined"
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    full = img

    # Shrink big screens: smaller upload, same token cost on Groq (fixed per image).
    if img.width > max_width:
        new_height = round(img.height * max_width / img.width)
        img = img.resize((max_width, new_height), Image.LANCZOS)

    buf = io.BytesIO()
    # Full colour detail (no chroma subsampling) and high quality: small coloured text, like code with
    # syntax highlighting, stays sharp enough to read. Costs a bigger upload, not more tokens.
    img.save(buf, format="JPEG", quality=92, subsampling=0)
    shot_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    _recent.append((shot_b64, full))
    del _recent[:-2]
    return shot_b64
