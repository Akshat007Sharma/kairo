"""Reads the text on a screenshot with the computer's own OCR, on the computer, for free:
Windows.Media.Ocr on Windows, Apple's Vision text recognition on a Mac.

Why: vision models misread small text, like code in an editor (they split lines, invent comments,
lose line numbers). Sending the exact text next to the screenshot lets the model quote and count
lines correctly. The words are put back together row by row, so an editor's line number ends up at
the start of its own line of code.

If OCR isn't available (or fails), screen_text() returns "" and the screenshot goes out on its own.
"""
import asyncio
import sys

MAX_CHARS = 5000      # about 1,300 tokens at most, so a busy screen can't eat the free per-minute limit
SCALE = 2             # Windows OCR reads small text (and underscores) much better at twice the size
COLUMN_GAP = 2.5      # a gap wider than this many text-heights splits a row into columns (sidebar | code)


def screen_text(img) -> str:
    """All text on the screenshot (a PIL image), row by row, top to bottom. "" if OCR isn't available."""
    if img is None or sys.platform not in ("win32", "darwin"):
        return ""
    try:
        words = _read_words_mac(img) if sys.platform == "darwin" else _read_words(img)
    except Exception:
        return ""   # OCR is a helper: if it fails, the question still goes out with the screenshot
    return _rows_to_text(words)


def _read_words(img):
    from PIL import Image
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        return []
    scale = SCALE
    while max(img.width, img.height) * scale > OcrEngine.max_image_dimension and scale > 1:
        scale -= 0.5
    big = img.convert("RGB").resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    r, g, b = big.split()
    alpha = Image.new("L", big.size, 255)
    writer = DataWriter()
    writer.write_bytes(Image.merge("RGBA", (b, g, r, alpha)).tobytes())   # Windows wants BGRA
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8,
                                                    big.width, big.height)

    async def recognize():
        return await engine.recognize_async(bitmap)

    result = asyncio.run(recognize())
    words = []
    for line in result.lines:
        for word in line.words:
            box = word.bounding_rect
            words.append((box.x / scale, box.y / scale, box.width / scale, box.height / scale, word.text))
    return words


def _read_words_mac(img):
    """Apple Vision. It returns whole lines (not single words) with boxes measured from the bottom left."""
    import io

    import Vision
    from Foundation import NSData

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    data = NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(False)   # code isn't English: don't "correct" it
    ok, _ = handler.performRequests_error_([request], None)
    if not ok:
        return []
    w, h = img.width, img.height
    words = []
    for obs in request.results() or []:
        best = obs.topCandidates_(1)
        if not best:
            continue
        box = obs.boundingBox()   # 0..1, origin at the bottom left
        x, y = box.origin.x * w, (1 - box.origin.y - box.size.height) * h
        words.append((x, y, box.size.width * w, box.size.height * h, str(best[0].string())))
    return words


def _rows_to_text(words) -> str:
    """Group words whose middles are at the same height into one row, then join each row left to right."""
    if not words:
        return ""
    words = sorted(words, key=lambda w: w[1] + w[3] / 2)
    rows, row = [], [words[0]]
    for word in words[1:]:
        middle = word[1] + word[3] / 2
        row_middle = sum(w[1] + w[3] / 2 for w in row) / len(row)
        height = max(w[3] for w in row)
        if abs(middle - row_middle) <= height * 0.5:
            row.append(word)
        else:
            rows.append(row)
            row = [word]
    rows.append(row)

    out = []
    for row in rows:
        row.sort(key=lambda w: w[0])
        height = max(w[3] for w in row)
        text, right = "", None
        for x, _, width, _, word in row:
            if right is None:
                text = word
            elif x - right > height * COLUMN_GAP:
                text += "  |  " + word        # far apart: a different column of the screen
            else:
                text += " " + word
            right = x + width
        out.append(text.replace("�", "?"))
    text = "\n".join(out)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit("\n", 1)[0] + "\n[... more text on screen, cut to save tokens]"
    return text
