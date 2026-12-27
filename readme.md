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
| **AI-powered answers** | Uses the pending conversation to answer short questions and longer scenarios, automatically or with Answer now |
| **Always on top** | Sits above all other windows so you can glance at it while talking |
| **Adjustable opacity** | Slide to make it more or less transparent – blend it into your desktop |
| **Live transcript panel** | Review captured speech and previous answers in the scrollable conversation history |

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

### Longer scenarios and conversations

The app keeps all transcript chunks for the pending question or scenario,
including background statements, examples, and constraints. Audio chunks are
transcription segments; their duration does not limit how long a scenario can be.
Transcription continues while the answer model is working.

By default, automatic answers wait for a **3-second pause** in speech and for
queued transcription to finish. Change **Settings > Answer Pause Duration**
for speakers who pause longer. Scenario setup without a complete request stays
pending, and an answer generated before new speech arrives is discarded.

For scenarios with long pauses between details:

1. Press **Start**, then enable **Hold scenario** before the explanation begins.
2. Let the speaker finish the background and the final question.
3. Press **Answer now**. The app flushes buffered audio, finishes transcription,
   and answers using the accumulated scenario. Hold remains enabled for the next
   scenario; turn it off to resume automatic answers.

Scenario answers can use 4-8 concise sentences or steps covering the approach,
constraints, tradeoffs, and validation. Recent completed exchanges are supplied
separately as context for follow-up questions. **Clear** discards the current
scenario and prior context; **Stop**, then **Start**, begins a fresh session.

If transcription fails, its audio stays in memory and subsequent chunks wait
behind it. **Answer now** retries without skipping the failed part. Answer
failures retain the transcript for the same retry. Stop or Clear discards pending
work. Actual transcription and request detection still depend on the audio
quality and the selected models.

Use **loopback** for remote conversations. **Microphone** mode processes speech
from the microphone for in-person conversations. In **both** mode only loopback
speech is used for answers, so the candidate's microphone does not trigger them.
Changing the audio source takes effect after Stop and Start.

### Test locally without audio or an API key

Double-click `test.bat`. It starts the same UI and processing pipeline in
offline test mode, then feeds three sample interview questions and a scenario
split across four chunks through it. You can also press **Test** in the overlay.
Test mode uses no microphone, loopback device, or network and does not replace
your saved API key.
Press **Start** in the overlay to begin the sample questions.

Run the offline regression checks with:

```cmd
python -m unittest discover -s tests -v
```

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
| `both` | Captures microphone and system audio; only system audio is processed for answers |
| `microphone` | In-person interview in the same room |
| `loopback` *(default)* | Answer based on what comes through your speakers/headphones |

Configure via **⚙ Settings → Audio Source**.

---

## 🏗️ Project Structure

```
aianswer/
├── main.py           # App controller – wires everything together
├── conversation.py   # Pending scenario, pause timing, and follow-up context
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
| **LLM Model** | `llama-3.1-8b-instant` (fast default), `openai/gpt-oss-20b`, or `openai/gpt-oss-120b` |
| **Whisper Model** | `whisper-large-v3` (most accurate) or `whisper-large-v3-turbo` (faster) |
| **Audio Source** | `both` / `microphone` / `loopback` |
| **Audio Chunk Duration** | Maximum seconds per transcription segment (5-30 s); does not limit scenario length |
| **Silence Duration** | Pause that flushes an audio segment (0.5-3 s) |
| **Answer Pause Duration** | Pause before an automatic answer (1.5-10 s, default 3 s); also waits for audio flushing and transcription |

---

## 🛡️ Privacy

- Your API key is stored locally in `~/.aianswer_config.json`.
- Audio is sent to Groq's API over HTTPS for transcription and answer generation.
- No audio is stored locally or sent anywhere else.
