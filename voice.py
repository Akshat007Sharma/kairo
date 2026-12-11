"""Voice: record the microphone, turn speech into text (Groq Whisper), read answers aloud (Windows voice).

Nothing is recorded until you click the mic button, and recordings stay in memory (never saved to disk).
"""
import asyncio
import ctypes
import io
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path

import sounddevice as sd
from groq import Groq

from keystore import load_key

RATE = 16000  # samples per second: plenty for speech, small to upload


class Recorder:
    def __init__(self):
        self.stream = None
        self.chunks = []

    def start(self):
        self.chunks = []
        self.stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                        callback=lambda data, frames, t, status: self.chunks.append(bytes(data)))
        self.stream.start()

    def cancel(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        self.chunks = []

    def stop(self) -> bytes:
        """Stop recording and return a WAV file as bytes ('' if it was too short to contain speech)."""
        audio = b"".join(self.chunks)
        self.cancel()
        if len(audio) < RATE * 2 * 0.4:  # under 0.4 seconds
            return b""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(RATE)
            wav.writeframes(audio)
        return buf.getvalue()


def transcribe(wav_bytes: bytes, model: str) -> str:
    """Speech to text. Runs in a worker thread. The language is detected automatically."""
    client = Groq(api_key=load_key())
    text = client.audio.transcriptions.create(
        file=("speech.wav", wav_bytes), model=model, response_format="text")
    return str(text).strip()


def speech_text(markdown: str) -> str:
    """Make an answer fit for reading aloud: drop diagrams and formatting symbols."""
    text = re.sub(r"```.*?(```|\Z)", " ", markdown, flags=re.DOTALL)   # diagrams can't be read aloud
    text = re.sub(r"[*`#]", "", text)
    text = text.replace("•", " ")
    return re.sub(r"\s+", " ", text).strip()


def speech_chunks(text: str, final: bool) -> list:
    """Pieces of a (possibly still growing) answer that are ready to be read aloud.

    The first piece is kept short (up to the first comma or full stop in the first 6 words, else
    6 words), because making audio takes about a second per piece: a short first piece means the
    voice starts almost as soon as the words appear. The rest is cut into sentences. While the answer
    is still arriving (final=False), anything that may still grow is held back. The cuts never
    change as more text arrives, so pieces already spoken stay valid.
    """
    words = text.split()
    if not words:
        return []
    cut = None
    for i, w in enumerate(words[:6]):
        if i >= 2 and w[-1] in ".!?,;:" and (final or i < len(words) - 1):
            cut = i + 1
            break
    if cut is None:
        if len(words) > 6:
            cut = 6
        elif final:
            cut = len(words)
        else:
            return []          # too early to tell where the first piece ends
    chunks = [" ".join(words[:cut])]
    rest = split_sentences(" ".join(words[cut:]))
    if not final:
        rest = rest[:-1]       # the last sentence may still be growing
    return chunks + rest


class SystemSpeaker:
    """Reads text aloud with the voice that comes with the computer (Windows: System.Speech, Mac: say).
    No install, no limits, works offline."""
    SCRIPT = ("[Console]::InputEncoding = [Text.Encoding]::UTF8; Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Rate = {rate}; "
              "$s.Speak([Console]::In.ReadToEnd())")

    def __init__(self, rate=1):
        self.rate = rate
        self.proc = None

    def speak(self, text: str):
        self.stop()
        if not text:
            return
        if sys.platform == "darwin":
            self.proc = subprocess.Popen(["say", "-f", "-"], stdin=subprocess.PIPE)   # reads the text from stdin
        else:
            self.proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", self.SCRIPT.format(rate=self.rate)],
                stdin=subprocess.PIPE, creationflags=0x08000000)  # no console window
        self.proc.stdin.write(text.encode("utf-8"))
        self.proc.stdin.close()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None


def split_sentences(text: str, max_len=300) -> list:
    """Cut text into sentence-sized pieces so the first one can start playing quickly."""
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    out = []
    for p in parts:
        p = p.strip()
        while len(p) > max_len:  # very long run-on: cut at a space
            cut = p.rfind(" ", 0, max_len)
            cut = cut if cut > 0 else max_len
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            out.append(p)
    return out


def _mci(command: str) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.winmm.mciSendStringW(command, buf, 255, 0)
    return buf.value


class Speaker:
    """Reads text aloud with a natural-sounding Microsoft neural voice (edge-tts, needs internet).

    The text is turned into speech one sentence at a time, so the first sentence starts quickly.
    If the online voice is not reachable, it falls back to the Windows voice automatically.
    """

    def __init__(self, voice="en-US-AvaNeural", rate="+0%", local_voice=""):
        self.voice = voice
        self.rate = rate
        self.local_path = Path(__file__).parent / "voices" / f"{local_voice}.onnx" if local_voice else None
        self.local = None  # the offline Piper voice, loaded on first use
        self.fallback = SystemSpeaker()
        self.generation = 0  # bumped on every speak/stop so older playback knows to quit
        self.lock = threading.Lock()
        self.play_lock = threading.Lock()  # only one sentence plays at a time
        self.on_start = None    # called (from a worker thread) when the first sound of an answer starts playing
        self.announced = None   # the stream generation that has already called on_start
        if not self.local_path:   # load the online voice library now, so the first answer does not wait for it
            threading.Thread(target=lambda: __import__("edge_tts"), daemon=True).start()

    def speak(self, text: str):
        """Read a finished text aloud."""
        if not text:
            self.stop()
            return
        self.start_stream()
        for sentence in split_sentences(text):
            self.feed(sentence)
        self.end_stream()

    # Streaming: start talking while the answer is still arriving.
    #   start_stream() once, feed(sentence) for each finished sentence, end_stream() when the answer is complete.
    def start_stream(self):
        self.stop()
        with self.lock:
            gen = self.generation
        self.sentences = queue.Queue()
        threading.Thread(target=self._run, args=(self.sentences, gen), daemon=True).start()

    def feed(self, sentence: str):
        if sentence.strip():
            self.sentences.put(sentence.strip())

    def end_stream(self):
        self.sentences.put(None)

    def stop(self):
        with self.lock:
            self.generation += 1
        if getattr(self, "sentences", None) is not None:
            self.sentences.put(None)   # lets the old sound-making thread finish instead of waiting forever
        self.fallback.stop()  # the playing loop notices the new generation and closes its own sound

    def _alive(self, gen):
        return gen == self.generation

    def _announce(self, gen):
        """Tell the app the voice is audible now (once per answer), so the text can follow it."""
        if self.announced != gen and self._alive(gen):
            self.announced = gen
            if self.on_start:
                try:
                    self.on_start()
                except Exception:  # noqa: BLE001
                    pass

    def _run(self, sentences, gen):
        files = queue.Queue()
        threading.Thread(target=self._synthesize, args=(sentences, gen, files), daemon=True).start()
        while True:
            item = files.get()
            if item is None:
                return
            if isinstance(item, tuple):   # ("FAIL", rest): online voice unavailable, the built-in voice reads the rest
                if self._alive(gen) and item[1]:
                    self._announce(gen)
                    self.fallback.speak(item[1])
                return
            if self._alive(gen):
                self._play(item, gen)
            try:
                os.remove(item)
            except OSError:
                pass

    def _local_voice(self):
        if self.local is None:
            from piper import PiperVoice
            self.local = PiperVoice.load(str(self.local_path))
        return self.local

    def _synthesize(self, sentences, gen, files):
        """Turn each sentence into a sound file as soon as it arrives (the next one is made while one plays)."""
        use_local = bool(self.local_path and self.local_path.exists())
        if not use_local:
            import edge_tts
        while True:
            sentence = sentences.get()
            if sentence is None or not self._alive(gen):
                files.put(None)
                return
            fd, path = tempfile.mkstemp(suffix=".wav" if use_local else ".mp3", prefix="kairo_")
            os.close(fd)
            try:
                if use_local:
                    with wave.open(path, "wb") as w:
                        self._local_voice().synthesize_wav(sentence, w)
                else:
                    asyncio.run(edge_tts.Communicate(sentence, self.voice, rate=self.rate).save(path))
            except Exception:
                os.remove(path)
                rest = [sentence]
                while (more := sentences.get()) is not None:   # wait for the rest of the answer
                    rest.append(more)
                files.put(("FAIL", " ".join(rest)))
                return
            files.put(path)

    def _play(self, path, gen):
        import time
        if sys.platform == "darwin":   # Mac: the built-in afplay player; stopping = ending that process
            with self.play_lock:
                if not self._alive(gen):
                    return
                self._announce(gen)
                proc = subprocess.Popen(["afplay", path])
                while self._alive(gen) and proc.poll() is None:
                    time.sleep(0.05)
                if proc.poll() is None:
                    proc.terminate()
            return
        with self.play_lock:
            if not self._alive(gen):
                return
            _mci("close kairo_voice")
            kind = "waveaudio" if path.endswith(".wav") else "mpegvideo"
            _mci(f'open "{path}" type {kind} alias kairo_voice')
            self._announce(gen)
            _mci("play kairo_voice")
            while self._alive(gen) and _mci("status kairo_voice mode") == "playing":
                time.sleep(0.05)
            _mci("close kairo_voice")
