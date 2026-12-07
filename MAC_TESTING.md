# Testing Kairo on a Mac

The Mac version was written on Windows and has not run on a real Mac yet. This page is for whoever
tries it first. Please note what happens at each step (a screenshot helps a lot).

Needs a Mac with Apple Silicon (M1 or newer) and macOS 12 or later.

## 1. Get it

Download `Kairo-mac.zip` (Akshat will send it), double-click it, and move `Kairo.app` into Applications.

## 2. First open

Kairo isn't signed with a paid Apple developer account, so macOS blocks a normal double-click.

- Right-click `Kairo.app` > **Open** > **Open**.
- If macOS still refuses: System Settings > Privacy & Security, scroll down, click **Open Anyway**.

## 3. Permissions (macOS asks for each one once)

| Permission | When | Why |
|---|---|---|
| Input Monitoring | first start | to notice the hotkey (Ctrl+Option+K) from any app |
| Screen Recording | first question | to take the screenshot |
| Microphone | first time you click the mic | voice questions |

After switching on Input Monitoring or Screen Recording, **quit Kairo (Cmd+Q) and open it again**:
macOS only applies those two after a restart of the app.

## 4. Checklist

Write ✓ or what went wrong.

1. The setup window opens. "No, show me how" opens the 7-slide guide. The arrows and ← → keys work.
2. Right-click the key box: the menu shows **Paste** and **Clear**. Paste works.
3. After saving the key, Ctrl+Option+K opens the bar at the bottom of the screen.
4. The bar has rounded corners and you can see through it. The close and minimize buttons are on the **left**.
5. **You can type in the question box right away** (this is the part most likely to go wrong on a Mac).
6. Ask "what is on my screen?": the dots pulse, then the answer streams in.
7. Open some code and ask "explain lines 1 to 10": the line numbers match the editor.
8. Drag over the answer to select it, press Cmd+C, and paste it somewhere: the text is there.
9. Esc closes the bar and you are back in the app you were using.
10. Click the speaker icon and ask something: the answer is read aloud.
11. Click the mic, speak, click again: your words appear in the box.
12. Open Kairo again (from Applications) while it's running: the existing bar or setup comes forward
    instead of a second copy.
13. The **Kairo** menu in the top menu bar has Settings, Change API key, and the rest. Cmd+Q quits.

## If it crashes

There is a log at `~/Library/Application Support/Kairo/kairo.log`. Send that file.
