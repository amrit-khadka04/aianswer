"""
AI Interview Assistant – main controller.

Wires together:
  AudioCapture  →  GroqAPI (Whisper)  →  GroqAPI (LLM)  →  OverlayWindow
"""

import queue
import sys
import threading
import time

try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:
    print("ERROR: tkinter not found. Python must be installed with tkinter support.")
    sys.exit(1)

from audio_capture import AudioCapture
from config import Config
from groq_api import GroqAPI
from ui import OverlayWindow, SettingsDialog

# Maximum number of recent transcript chunks kept for LLM context
_MAX_HISTORY = 8


class AIInterviewAssistant:
    """Application controller – created once, runs until the window closes."""

    def __init__(self):
        self._cfg = Config()

        self._groq = GroqAPI(
            api_key=self._cfg.get("groq_api_key", ""),
            llm_model=self._cfg.get("llm_model"),
            whisper_model=self._cfg.get("whisper_model"),
        )

        self._audio_queue: queue.Queue = queue.Queue()
        self._transcript_history: list = []
        self._running = False
        self._worker_thread: threading.Thread = None

        # Build the overlay window
        self._window = OverlayWindow(
            config=self._cfg,
            on_start=self._start_recording,
            on_stop=self._stop_recording,
            on_settings=self._show_settings,
        )

        # Build the audio capture component
        self._audio = AudioCapture(
            on_audio_chunk=self._on_audio_chunk,
            chunk_duration=self._cfg.get("chunk_duration", 15),
            audio_source=self._cfg.get("audio_source", "loopback"),
            silence_threshold=self._cfg.get("silence_threshold", 800),
            silence_duration=self._cfg.get("silence_duration", 1.5),
        )

    # ------------------------------------------------------------------
    # Audio callback (called from capture threads)
    # ------------------------------------------------------------------

    def _on_audio_chunk(self, audio_bytes: bytes, sample_rate: int,
                        channels: int, source: str):
        """Receive an audio chunk from a capture thread and enqueue it for processing.

        Chunks from the microphone are intentionally dropped so that the user's
        own voice never triggers an answer — only the interviewer's audio
        (captured via system-audio loopback) is processed.
        """
        if self._running and source == "loopback":
            self._audio_queue.put((audio_bytes, sample_rate, channels, source))

    # ------------------------------------------------------------------
    # Background worker
    # ------------------------------------------------------------------

    def _worker(self):
        """
        Continuously pulls audio chunks from the queue, transcribes them
        via Groq Whisper, then asks the LLM for a crisp interview answer.
        """
        while self._running:
            try:
                item = self._audio_queue.get(timeout=1.0)
            except queue.Empty:
                continue

            audio_bytes, sample_rate, channels, source = item

            try:
                # ── Step 1: Transcribe ───────────────────────────────
                self._window.set_status(
                    f"🔄  Transcribing {source} audio…", "#fbbf24"
                )
                text = self._groq.transcribe(audio_bytes, sample_rate, channels)

                if not text:
                    self._window.set_status(
                        "🎙  Recording (no speech detected)…", "#60a5fa"
                    )
                    self._audio_queue.task_done()
                    continue

                # Append to rolling transcript display
                self._window.append_transcript(f"[{source}] {text}")

                # Keep a rolling history window
                self._transcript_history.append(text)
                if len(self._transcript_history) > _MAX_HISTORY:
                    self._transcript_history = self._transcript_history[-_MAX_HISTORY:]

                # ── Step 2: Generate answer ──────────────────────────
                self._window.set_status("🧠  Generating answer…", "#a78bfa")

                recent = " ".join(self._transcript_history[-5:])
                question, answer = self._groq.get_answer(recent)

                # Only update the display when we have a substantive answer
                # – skip placeholder / "still-listening" responses so that
                #   a good previous answer is not replaced mid-sentence.
                _PLACEHOLDER_QUESTIONS = {
                    "Listening…", "Listening...",
                    "Detected question…", "Detected question...",
                }
                _PLACEHOLDER_ANSWERS = {
                    "Waiting for question…", "Waiting for question...",
                }
                if (question not in _PLACEHOLDER_QUESTIONS
                        and answer not in _PLACEHOLDER_ANSWERS):
                    self._window.update_display(question, answer)

                self._window.set_status("🎙  Recording and analysing…", "#f87171")

            except Exception as exc:
                print(f"[Worker] {exc}")
                self._window.show_error(str(exc)[:60])
                time.sleep(1)
            finally:
                try:
                    self._audio_queue.task_done()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Recording lifecycle
    # ------------------------------------------------------------------

    def _start_recording(self):
        """Called when the user presses ▶ Start."""
        # Refresh settings in case they were updated
        self._groq.update_api_key(self._cfg.get("groq_api_key", ""))
        self._groq.llm_model = self._cfg.get("llm_model")
        self._groq.whisper_model = self._cfg.get("whisper_model")
        self._audio.chunk_duration = self._cfg.get("chunk_duration", 15)
        self._audio.audio_source = self._cfg.get("audio_source", "loopback")
        self._audio.silence_threshold = self._cfg.get("silence_threshold", 800)
        self._audio.silence_duration = self._cfg.get("silence_duration", 1.5)

        self._running = True

        if self._audio.available:
            self._audio.start()
        else:
            self._window.show_error(
                "Audio capture unavailable. Run setup.bat to install pyaudiowpatch."
            )

        self._worker_thread = threading.Thread(
            target=self._worker, daemon=True, name="answer-worker"
        )
        self._worker_thread.start()

    def _stop_recording(self):
        """Called when the user presses ⏹ Stop or closes the window."""
        self._running = False
        self._audio.stop()

        if self._worker_thread:
            self._worker_thread.join(timeout=3)
            self._worker_thread = None

        # Drain the queue
        while not self._audio_queue.empty():
            try:
                self._audio_queue.get_nowait()
                self._audio_queue.task_done()
            except Exception:
                break

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------

    def _show_settings(self):
        dialog = SettingsDialog(self._window, self._cfg)
        self._window.wait_window(dialog)

        if dialog.result:
            # Apply updated settings to live objects
            self._groq.update_api_key(self._cfg.get("groq_api_key", ""))
            self._groq.llm_model = self._cfg.get("llm_model")
            self._groq.whisper_model = self._cfg.get("whisper_model")
            self._audio.chunk_duration = self._cfg.get("chunk_duration", 15)
            self._audio.audio_source = self._cfg.get("audio_source", "loopback")
            self._audio.silence_threshold = self._cfg.get("silence_threshold", 800)
            self._audio.silence_duration = self._cfg.get("silence_duration", 1.5)

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def run(self):
        """Start the application event loop."""
        # Prompt for API key on first launch
        if not self._cfg.get("groq_api_key"):
            self._window.after(400, self._show_settings)

        try:
            self._window.mainloop()
        finally:
            self._stop_recording()
            self._audio.cleanup()


# ---------------------------------------------------------------------------

def main():
    app = AIInterviewAssistant()
    app.run()


if __name__ == "__main__":
    main()
