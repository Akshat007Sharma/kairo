# Kairo

Press a hotkey, ask a typed question about what's on your screen, get the answer in a small bar at the bottom. Windows only.

## How it works

1. `Ctrl+Alt+K` opens the bar. Nothing is captured yet.
2. You type a question and press Enter. At that moment Kairo hides the bar for a split second, takes a fresh screenshot of your main monitor (in memory only, never saved), and sends it with your question to Groq.
3. Short replies like "next", "ok", "got it" or "explain that again" skip the screenshot and send text only (saves your Groq limit; the top line of the bar says "No new screenshot"). Anything else, or anything that mentions the screen ("this slide", "look again"), gets a fresh screenshot. Follow-ups about the same thing also skip it: Kairo compares the new screen with the last one on your PC, and if nothing meaningful changed it asks with text only, and only looks at the screen again if the model says it has to (it replies `[[NEED_SCREEN]]`, which you never see). Turn all of this off with `"skip_screenshot_for_replies": false`. Every other follow-up gets its own fresh screenshot, so it always sees what is on screen *now*. Earlier screenshots are dropped from the chat (only the text is kept).
4. `Esc` closes the bar, throws the chat away, and gives focus back to the app you were in.
5. Pressing the hotkey while the bar is open starts a fresh chat with a new screenshot.
   To keep the open chat instead, set `"hotkey_while_open": "keep_chat"` in `config.json`.

## Voice (optional, off until you use it)

- **Mic button:** click once and speak, click again when done. Your speech is turned into text with Groq Whisper (`whisper-large-v3-turbo`) and sent as your question. Nothing is recorded until you click, and the audio is never saved. Esc cancels a recording.
- **Speaker button:** when on, each answer is read aloud. By default this uses an offline neural voice (Piper, `en_GB-alba-medium`, about 63 MB in the `voices` folder, nothing leaves your PC). Set `tts_local_voice` to `en_US-lessac-medium` for a US voice, or to `""` to use the online voice described next. Download more with `.venv\Scripts\python -m piper.download_voices --download-dir voices <name>`. The online option is a natural Microsoft neural voice (free, via the `edge-tts` package, needs internet). The answer text is sent to Microsoft's online speech service to do this. It is an unofficial endpoint and could stop working; if it fails, Kairo falls back to the robotic offline Windows voice automatically. Change the voice with `tts_voice` in `config.json` (e.g. `en-US-AriaNeural`, `en-US-AvaNeural`, `en-IN-PrabhatNeural` for male) and the speed with `tts_rate` (e.g. `"+10%"`). Diagrams are skipped. Your choice is remembered. Asking a new question or closing the bar stops the voice.
- If the mic gives an error, check Windows Settings > Privacy & security > Microphone and allow desktop apps.
- Settings in `config.json`: `stt_model`, and `voice_auto_send` (`false` = the transcript waits for you to press Enter).

## Setup (once)

1. Get a free API key at https://console.groq.com/keys
2. Start Kairo. With no key yet, a setup window asks "Do you have a Groq key?".
   - **Yes:** paste the key (hidden as dots) and press Save. Kairo checks it with Groq first (one tiny request, no screenshot) and only saves it if it works.
   - **No, show me how:** a 5-slide guide with arrows (and a button that opens console.groq.com). The window is a normal one, so you can minimize it while you get the key in your browser. "Close guide" takes you back to the key box.
   - The slide pictures are drawn mockups. To use real screenshots, put `slide1.png` to `slide5.png` (about 520 x 150 pixels) in a `guide` folder next to `kairo.py`.
   The key is saved encrypted in `%APPDATA%\Kairo\groq_key.dat` (Windows DPAPI, so only your Windows account on this PC can read it), outside the project folder, so it never reaches git or OneDrive. Older plain-text `groq_key.txt` files are encrypted and deleted automatically.
   To change it later: right-click the tray icon, then **Change API key**. To forget it completely, choose **Remove saved API key** (asks first, then shows the setup window again). A `GROQ_API_KEY` environment variable wins over the file.
3. Dependencies are already installed in `.venv`. On a fresh copy:
   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

## Backup key (optional)

If Groq says "wait" (rate limit), Kairo can ask a free OpenRouter model instead, so you do not have to wait. Add the key at the end of first-time setup, or any time from the tray menu: **Backup key (OpenRouter)**. The setup window has a short guide for getting one. The top line of the bar says "Backup model" when an answer came from it.
- No backup key yet? When Groq's free limit is reached, the bar says how long to wait and shows a **Get a free OpenRouter key** link. It opens openrouter.ai/keys in your browser and Kairo's "paste your OpenRouter key" window. Your question stays in the box, so you can press Enter to ask again.
- The model is `backup_model` in `config.json` (default `google/gemma-4-31b-it:free`). Model names change, so check openrouter.ai/models if it stops working.
- Free OpenRouter models are weaker and reportedly capped at about 50 requests a day. Questions sent to them go to OpenRouter and the model's provider.
- If the backup fails with a "data policy" message, check your OpenRouter privacy settings: some free models are only available if you allow them.
- Using one key per person is fine. Do not make several accounts to get around limits: Groq's policy forbids it.

## Run

Double-click the **Kairo** shortcut on your Desktop. No window opens: Kairo sits in the tray (bottom-right of the taskbar, maybe under the ^ arrow) and waits for the hotkey.
Right-click the tray icon, then **Quit Kairo** to stop it. If it ever fails to start, the reason is in `%APPDATA%\Kairo\kairo.log`.

From a terminal instead (shows errors live):

```powershell
.venv\Scripts\python kairo.py
```

## The bar

Dark navy glass with rounded corners, the same look as the promo video. The whole chat stays in the bar: each question ("You: ...") with its answer under it, newest at the bottom (scroll up for earlier ones; a new hotkey press starts a fresh chat). Three blue dots pulse while Kairo thinks, and the answer streams in with a blue block cursor. Key terms in **bold** are shown in light blue. Drag over the answer to select it (drag past the top or bottom edge and it scrolls along), double-click for a word, triple-click for a line, then Ctrl+C. Right-click the answer for Copy and Copy all. Below is the question box ("Ask about your screen…", then "Ask a follow-up…"), the mic, the speaker and the round send button. It slides up and fades in when opened, and sinks away when you press Esc. Windows can't blur what is behind a Tkinter window, so the glass is see-through but not frosted.

## Settings window

Click the gear on the bar, or right-click the tray icon and choose **Settings**. Changes apply straight away and are remembered (in `%APPDATA%\Kairo\window.json`, which wins over `config.json` for these):
- **Background** slider (10% to 100%): how see-through the dark background is.
- **Words** slider (40% to 100%): how solid the words, icons and question box are. The two are separate: the bar is two windows stacked on top of each other (a dark backing window, and the words window in front whose empty parts are fully transparent). Click any empty part of the bar to drag it; its edges resize it.
- **Read answers aloud** on/off.
- **Skip the screenshot on short follow-ups** on/off.
- Buttons for **Change Groq key**, **Backup key** and **Remove key**.

## Settings (`config.json`)

| Key | What it does |
| --- | --- |
| `model` | Groq model ID. Change it here when Groq renames or retires models. |
| `hotkey` | e.g. `ctrl+alt+k`, `ctrl+shift+space`, `alt+f9`. Modifiers: ctrl, alt, shift, win. |
| `capture_when` | `ask` (default): new screenshot with every question. `hotkey`: one screenshot when the hotkey is pressed, reused for follow-ups. |
| `hotkey_while_open` | `new_chat` (default) or `keep_chat`. |
| `opacity` | How solid the background is: 1.0 is fully solid, lower is more see-through (default 0.78). |
| `text_opacity` | How solid the words are (default 1.0, minimum 0.4). |
| `max_image_width` | Screenshots wider than this are shrunk before sending. |
| `read_screen_text` | Also read the text on screen with the computer's built-in OCR (Windows OCR, or Apple's Vision on a Mac) and send it with the screenshot, so code and small text are quoted and line-numbered correctly. |
| `max_answer_tokens` | Upper limit on answer length. |
| `history_exchanges` | How many earlier question/answer pairs are sent with each new question (default 4). Older ones stay on screen, but the model stops seeing them, so long sessions don't get more expensive. |
| `system_prompt` | The instructions the model gets before your question. |

## Files

- `kairo.py`: the bar (Tkinter) and the glue between everything
- `hotkey.py`: global hotkey via Windows' `RegisterHotKey`
- `capture.py`: screenshot to base64 JPEG (mss + Pillow)
- `ocr.py`: reads the text on a screenshot with Windows' own OCR, row by row (sent next to the screenshot)
- `assistant.py`: chat history and the Groq call
- `voice.py`: microphone recording, speech to text, reading answers aloud
- `settings_window.py`: the settings window (opacity slider, toggles, key buttons)
- `setup_window.py`: first-run key window and the how-to-get-a-key slideshow
- `icons.py`: the smooth line icons on the bar (gear, mic, speaker, send)
- `markdown_view.py`: shows bold, bullets and text diagrams in the answer

## Known limits

- Groq counts each image as about 2,048 input tokens, and every question sends one image. The rate-limit table on Groq's docs shows 8K tokens/minute for this model, so expect roughly 3 questions a minute before hitting a rate limit. When that happens the Groq library first retries twice by itself; if it still fails, Kairo tells you which limit you hit and how long to wait. Check your real limits at https://console.groq.com/settings/limits
- Only the main monitor is captured.
- Real token counts for every answer are written to `%APPDATA%\Kairo\usage.log` (prompt, answer, total, and whether a screenshot was sent).
- The "same screen" check compares a small grey copy of the screen (taskbar ignored) and counts clearly changed pixels, so a new bullet or one changed word counts as a change.
- On Groq's free tier, check their data policy before sending anything private.

## Build the Windows download

```powershell
.venv\Scripts\python -m pip install pyinstaller
powershell -ExecutionPolicy Bypass -File build.ps1
```

This makes `dist\Kairo-windows.zip` (a `Kairo` folder with `Kairo.exe`, about 40 MB zipped). The offline Piper voice is left out to keep it small.

`build.ps1` first runs `pip-audit` on `requirements.txt` and stops if any dependency has a known vulnerability (install it with `.venv\Scripts\python -m pip install pip-audit`). After zipping it writes `dist\Kairo-windows.zip.sha256`. Paste that hash into the release notes so people can check their download with `Get-FileHash Kairo-windows.zip`.

## Security

- Nothing is captured until you ask. Each question sends one screenshot to Groq (or OpenRouter for the backup model). Close private windows first.
- API keys never go in the code or in git. They are stored encrypted with Windows DPAPI under your Windows account.
- Dependencies are checked with `pip-audit` before every build, and every download has a SHA-256 checksum.
- Found a security problem? Open a GitHub issue without the details, or contact the maintainer privately.

## Licence

All rights reserved, © 2026 Akshat Sharma. You may download and use the Kairo app; you may not copy, modify, rebrand or redistribute the code or the app. See `LICENSE`.
