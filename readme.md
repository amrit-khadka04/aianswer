# 🤖 AI Interview Assistant

A Windows desktop overlay that listens to your interview in real time and
displays crisp, AI-generated answers **only on your physical monitor** –
invisible to screen-sharing software, recording tools, and the interviewer.

---

## ✨ Features

| Feature | Detail |
|---|---|
| **Screen-capture invisible** | Uses `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` – the window shows on your monitor but appears black/absent in any screen share or recording |
| **Live audio capture** | Captures both your **microphone** (in-person voice) and **system audio loopback** (interviewer's voice through headphones/speakers in a remote call) |
| **Real-time transcription** | Streams audio chunks to **Groq Whisper** for fast, accurate speech-to-text |
| **AI-powered answers** | Sends the live transcript to a Groq LLM (Llama 3 / Mixtral) and gets a 2–4 sentence, interview-ready answer automatically |
| **Always on top** | Sits above all other windows so you can glance at it while talking |
| **Adjustable opacity** | Slide to make it more or less transparent – blend it into your desktop |
| **Live transcript panel** | Toggle a scrollable transcript to review what was heard |

---

## 🖥️ Requirements

- **Windows 10 version 2004 (build 19041) or later** *(for screen-capture exclusion)*
- **Python 3.9+** – download from [python.org](https://www.python.org/downloads/)
- A free **Groq API key** – create one at [console.groq.com](https://console.groq.com)

---

## 🚀 Quick Start

```
1. Double-click  setup.bat   ← installs all Python dependencies
2. Double-click  run.bat     ← launches the app
3. Click ⚙ Settings → paste your Groq API key → Save
4. Click ▶ Start
```

The overlay appears on your screen. Start your interview – the app listens,
transcribes, and shows the suggested answer automatically.

---

## 📦 Manual Installation

```cmd
pip install groq pyaudiowpatch numpy
python main.py
```

---

## 🎙️ Audio Source Options

| Setting | Use when… |
|---|---|
| `both` *(default)* | Remote interview – captures mic **and** system audio (interviewer through speakers) |
| `microphone` | In-person interview in the same room |
| `loopback` | You only want to answer based on what comes through your speakers/headphones |

Configure via **⚙ Settings → Audio Source**.

---

## 🏗️ Project Structure

```
aianswer/
├── main.py           # App controller – wires everything together
├── ui.py             # Overlay window + Settings dialog (tkinter)
├── audio_capture.py  # Dual-stream audio capture (mic + WASAPI loopback)
├── groq_api.py       # Groq Whisper transcription + LLM answer generation
├── config.py         # JSON-backed settings (~/.aianswer_config.json)
├── requirements.txt  # Python dependencies
├── setup.bat         # One-click Windows setup
└── run.bat           # One-click Windows launcher
```

---

## 🔒 How the Invisible Window Works

`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` instructs the Windows
Desktop Window Manager to exclude the window from any screen-capture or
recording surface. The window remains fully visible on the **physical
monitor** but appears absent in:

- Zoom / Teams / Google Meet screen share
- OBS Studio / any screen recorder
- Windows + Shift + S (Snipping Tool)
- Any third-party capture software

This is an official, documented Windows 10+ API — no hacks required.

---

## ⚙️ Settings Reference

| Setting | Description |
|---|---|
| **Groq API Key** | Your key from console.groq.com |
| **LLM Model** | `llama-3.3-70b-versatile` (best) or `llama3-8b-8192` (fastest) |
| **Whisper Model** | `whisper-large-v3` (most accurate) or `whisper-large-v3-turbo` (faster) |
| **Audio Source** | `both` / `microphone` / `loopback` |
| **Audio Chunk Duration** | Seconds of audio per Whisper request (3–15 s) |

---

## 🛡️ Privacy

- Your API key is stored locally in `~/.aianswer_config.json`.
- Audio is sent to Groq's API over HTTPS for transcription and answer generation.
- No audio is stored locally or sent anywhere else.
