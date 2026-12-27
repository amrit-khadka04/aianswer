"""
Configuration management for AI Interview Assistant.
Settings are persisted to ~/.aianswer_config.json.
"""

import json
import os

CONFIG_FILE = os.path.join(os.path.expanduser("~"), ".aianswer_config.json")


class Config:
    """JSON-backed configuration store."""

    _DEFAULT_LLM_MODEL = "llama-3.1-8b-instant"
    _RETIRED_LLM_MODELS = {
        "llama-3.3-70b-versatile",
        "llama3-8b-8192",
        "llama3-70b-8192",
        "mixtral-8x7b-32768",
    }

    DEFAULTS = {
        "groq_api_key": "",
        "llm_model": _DEFAULT_LLM_MODEL,
        "whisper_model": "whisper-large-v3",
        "chunk_duration": 15,       # max seconds of audio per transcription request
        "audio_source": "loopback", # "loopback" | "both" | "microphone"
        "silence_threshold": 800,   # int16 RMS amplitude below which audio counts as silence
        "silence_duration": 1.5,    # seconds of continuous silence that marks end-of-speech
        "answer_pause_duration": 3.0,  # seconds after speech stops before an automatic answer
        "window_alpha": 0.90,
        "window_x": 50,
        "window_y": 50,
        "window_width": 900,
        "window_height": 600,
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
                if self.data.get("llm_model") in self._RETIRED_LLM_MODELS:
                    self.data["llm_model"] = self._DEFAULT_LLM_MODEL
                    self.save()
                elif (self.data.get("window_width") == 540
                      and self.data.get("window_height") == 440):
                    self.data["window_width"] = self.DEFAULTS["window_width"]
                    self.data["window_height"] = self.DEFAULTS["window_height"]
                    self.save()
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
