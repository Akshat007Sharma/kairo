"""Talks to Groq. Holds one chat session: the screenshot plus all questions and answers."""
import json
import os
import re
import time
from pathlib import Path

import groq
import httpx
from groq import Groq

from keystore import load_backup_key, load_key
from capture import full_image
from ocr import screen_text
from plain_math import plain_math
from safety import check_answer, fixed_reply, wrap_screen_text

USAGE_LOG = Path(os.environ.get("APPDATA", ".")) / "Kairo" / "usage.log"   # token counts, one line per answer
SCREEN_TEXT = "[Text read from the screen by OCR, row by row. Line numbers and wording are reliable; it can drop symbols like _ \" or indentation, so check those in the screenshot. ' | ' separates columns.]"
NEED_SCREEN = "[[NEED_SCREEN]]"  # the model's way of saying "I have to look at the screen again"


class ChatSession:
    def __init__(self, config: dict, screenshot_b64: str = ""):
        self.config = config
        self.screenshot_b64 = screenshot_b64
        self.messages = [{"role": "system", "content": config["system_prompt"]}]
        self.used_backup = False  # True if the last answer came from the backup model
        self.last_print = None    # tiny fingerprint of the last screenshot sent, to notice when the screen changed

    def strip_images(self):
        """Forget old screenshots (they are re-sent, and counted, with every request)."""
        for m in self.messages:
            if m["role"] == "user" and isinstance(m["content"], list):
                m["content"] = m["content"][0]["text"].split("\n\n" + SCREEN_TEXT)[0]   # drop the OCR text too

    def to_send(self) -> list:
        """The messages actually sent: the instructions plus only the last few exchanges.

        Every request re-sends the whole chat, so a long study session gets more expensive with each
        question. Older exchanges are dropped (they stay visible on screen, the model just stops seeing them).
        """
        keep = 2 * int(self.config.get("history_exchanges", 4)) + 1   # the earlier pairs plus the new question
        return [self.messages[0]] + self.messages[1:][-keep:]

    def ask(self, question: str, screenshot_b64: str = "", on_text=None, text_only: bool = False,
            retry_shot: str = "") -> str:
        """Send a question and return the full answer. Runs in a worker thread.

        screenshot_b64: a fresh screenshot to send with this question (optional).
        on_text: called with the answer-so-far each time new text streams in.
        retry_shot: a screenshot kept ready; used only if the model answers that it needs to see the screen.
        """
        canned = fixed_reply(question)
        if canned:
            # Questions about who made Kairo / its instructions: fixed reply, no model is asked.
            self.used_backup, self.text_only_last = False, False
            self.messages += [{"role": "user", "content": question}, {"role": "assistant", "content": canned}]
            if on_text:
                on_text(canned)
            return canned
        if screenshot_b64:
            # Older screenshots are stale and cost ~2K tokens each, so keep only the newest.
            self.strip_images()
            text = question
            if self.config.get("read_screen_text", True):
                found = screen_text(full_image(screenshot_b64))   # exact words, so code isn't misread
                if found:
                    text += "\n\n" + SCREEN_TEXT + "\n" + wrap_screen_text(found)
            content = [
                {"type": "text", "text": text},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/jpeg;base64,{screenshot_b64}"}},
            ]
        else:
            if text_only:
                self.strip_images()  # no screen needed: send text only, so no image tokens are used
            content = question
        self.text_only_last = text_only and not screenshot_b64  # shown in the status chip
        self.messages.append({"role": "user", "content": content})

        client = Groq(api_key=load_key())
        raw = ""
        self.used_backup = False
        try:
            stream = client.chat.completions.create(
                model=self.config["model"],
                messages=self.to_send(),
                max_completion_tokens=self.config["max_answer_tokens"],
                temperature=float(self.config.get("temperature", 0.4)),  # lower = fewer made-up details
                stream=True,  # get the answer piece by piece instead of all at once
            )
            for chunk in stream:
                x_groq = getattr(chunk, "x_groq", None)   # Groq puts the token counts in the last piece here
                usage = getattr(x_groq, "usage", None) or getattr(chunk, "usage", None)
                if usage:
                    log_usage(usage, bool(screenshot_b64))
                if chunk.choices and chunk.choices[0].delta.content:
                    raw += chunk.choices[0].delta.content
                    shown = plain_math(check_answer(visible(raw), self.config["system_prompt"]), final=False)  # LaTeX -> plain text
                    if on_text and not (retry_shot and NEED_SCREEN.startswith(shown) and shown):
                        on_text(shown)
        except groq.RateLimitError:
            # Groq says "wait" (even after its own retries). Use the backup model if a key was added.
            backup_key = load_backup_key()
            if not backup_key:
                self.messages.pop()
                raise
            try:
                raw = ask_backup(backup_key, self.config, self.to_send())
                self.used_backup = True
            except Exception:
                self.messages.pop()
                raise
        except Exception:
            self.messages.pop()  # forget the failed question so a retry works cleanly
            raise

        answer = plain_math(check_answer(visible(raw), self.config["system_prompt"]))
        if retry_shot and answer.startswith(NEED_SCREEN):
            self.messages.pop()  # forget this text-only attempt and ask again, this time with the screenshot
            return self.ask(question, retry_shot, on_text=on_text)
        self.messages.append({"role": "assistant", "content": answer})
        return answer


def log_usage(usage, with_image: bool):
    """Write the real token counts Groq reports to usage.log, so the cost of a question can be checked."""
    try:
        USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with USAGE_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "image": with_image,
                                "prompt": usage.prompt_tokens, "answer": usage.completion_tokens,
                                "total": usage.total_tokens}) + "\n")
    except Exception:
        pass   # a log problem must never break an answer


def visible(raw: str) -> str:
    """Hide the model's <think>...</think> reasoning, including one that is still being written."""
    if raw.strip() and "<think>".startswith(raw.strip()):
        return ""  # the very start of a thinking tag, not real text yet
    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)
    text = re.sub(r"<think>.*\Z", "", text, flags=re.DOTALL)  # unfinished thinking block
    return text.strip()


def ask_backup(key: str, config: dict, messages: list) -> str:
    """Ask OpenRouter (an OpenAI-style API) instead of Groq. One request, the answer arrives all at once.

    Free models are often "temporarily rate-limited" because everyone shares them, so several are tried
    in order (config: backup_models) and the first one that answers wins.
    """
    models = config.get("backup_models") or [config.get("backup_model", "google/gemma-4-31b-it:free")]
    last = "no model answered"
    for model in models:
        try:
            response = httpx.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "messages": messages, # free backup models think silently first and that thinking counts here, so allow more room
                      "max_tokens": int(config.get("backup_max_tokens", 4000)),
                      "temperature": float(config.get("temperature", 0.4))},
                timeout=60)
        except httpx.HTTPError as e:
            last = f"{model}: {type(e).__name__}"
            continue
        if response.status_code != 200:
            try:
                detail = response.json()["error"]["message"]
            except Exception:  # noqa: BLE001
                detail = response.text[:120]
            last = f"{model} ({response.status_code}): {detail}"
            continue
        content = response.json()["choices"][0]["message"].get("content") or ""
        if content.strip():
            return content
        last = f"{model} sent an empty answer"
    raise RuntimeError(f"Backup model failed, {last}")
