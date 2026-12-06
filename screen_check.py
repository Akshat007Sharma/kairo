"""Decides whether a message needs a fresh look at the screen.

Short replies like "next", "ok", "got it" or "explain that again" are about the answer
you just got, not about the screen, so Kairo can skip the screenshot and send text only.
Anything else (or anything that mentions the screen) gets a fresh screenshot.
"""
import re

CONTINUE = (r"next|continue|go on|go ahead|proceed|carry on|what'?s next|whats next|and then|then what|"
            r"ok|okay|yes|yeah|yep|yup|sure|got it|i got it|i get it|understood|makes sense|"
            r"thanks|thank you|thx|cool|nice|great|alright|done|ready")
REEXPLAIN = (r"(explain|say|tell me)( that| it| this)? (again|simpler|more simply)|simpler|one more time|"
             r"more detail|(give me )?an example|i (don'?t|dont) (get|understand)( it| this| that)?|"
             r"i'?m confused|confused|(i )?(didn'?t|didnt) (get|understand)( it| that)?")
SCREEN_WORDS = {"screen", "slide", "page", "look", "see", "show", "image", "picture", "diagram", "code",
                "line", "now", "changed", "new", "here", "read", "visible", "window", "tab", "video", "again?"}
PATTERN = re.compile(rf"(?:(?:ok|okay|yes|yeah|so)\s+)?(?:{CONTINUE}|{REEXPLAIN})(?:\s+(?:please|thanks|thank you))?")


def needs_screenshot(question: str, has_earlier_chat: bool) -> bool:
    """True if this question should come with a fresh screenshot."""
    if not has_earlier_chat:
        return True  # the first question always looks at the screen
    text = re.sub(r"[^\w\s']", " ", question.lower())
    words = text.split()
    if not words or len(words) > 8 or SCREEN_WORDS & set(words):
        return True
    return not PATTERN.fullmatch(" ".join(words))
