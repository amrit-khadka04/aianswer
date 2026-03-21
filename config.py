"""
Configuration management for AI Interview Assistant.
Settings are persisted to ~/.aianswer_config.json.
"""

import json
import os

CONFIG_FILE = os.path.join(os.path.expanduser("~"), ".aianswer_config.json")


class Config:
    """JSON-backed configuration store."""

    DEFAULTS = {
        "groq_api_key": "",
        "llm_model": "llama-3.3-70b-versatile",
        "whisper_model": "whisper-large-v3",
        "chunk_duration": 15,       # max seconds of audio per transcription request
        "audio_source": "loopback", # "loopback" | "both" | "microphone"
        "silence_threshold": 800,   # int16 RMS amplitude below which audio counts as silence
        "silence_duration": 1.5,    # seconds of continuous silence that marks end-of-speech
        "window_alpha": 0.90,
        "window_x": 50,
        "window_y": 50,
        "window_width": 540,
        "window_height": 440,
    }

    def __init__(self):
        self.data = dict(self.DEFAULTS)
        self._load()

    def _load(self):
        try:
            if os.path.exists(CONFIG_FILE):
                with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
                    saved = json.load(fh)
                self.data.update(saved)
        except Exception:
            pass

    def save(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2)
        except Exception:
            pass

    def get(self, key, default=None):
        return self.data.get(key, default if default is not None else self.DEFAULTS.get(key))

    def set(self, key, value):
        self.data[key] = value
        self.save()
