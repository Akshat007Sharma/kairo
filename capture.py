"""Screen capture. The screenshot only ever lives in memory, never on disk."""
import base64
import io

import mss
from PIL import Image


def grab_screen_as_base64(max_width: int) -> str:
    """Screenshot the primary monitor and return it as a base64 JPEG string."""
    with mss.MSS() as sct:
        shot = sct.grab(sct.monitors[1])  # monitors[0] is "all screens combined"
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    # Shrink big screens: smaller upload, same token cost on Groq (fixed per image).
    if img.width > max_width:
        new_height = round(img.height * max_width / img.width)
        img = img.resize((max_width, new_height), Image.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")
