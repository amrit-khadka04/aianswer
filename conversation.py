"""Keep a complete pending scenario and coordinate asynchronous answers."""

from collections import deque
from dataclasses import dataclass
import threading
import time


@dataclass(frozen=True)
class AnswerRequest:
    epoch: int
    revision: int
    activity: int
    transcript: str
    context: str
    manual: bool


class Conversation:
    """Thread-safe state for one recording session.

    Pending speech is never trimmed by chunk count. Only completed exchanges
    have a bounded context window, so a long setup survives until answered.
    """

    def __init__(self, holding=False):
        self._lock = threading.Lock()
        self._pending = []
        self._history = deque(maxlen=3)
        self._epoch = 0
        self._revision = 0
        self._activity = 0
        self._last_speech = 0.0
        self._pending_audio = 0
        self._last_attempt = None
        self._holding = holding
        self._manual = False
        self._flushing = False

    def speech_activity(self, timestamp):
        with self._lock:
            self._last_speech = max(self._last_speech, timestamp)
            self._activity += 1

    def receive_audio(self):
        with self._lock:
            self._pending_audio += 1
            self._activity += 1
            return self._epoch

    def audio_is_current(self, epoch):
        with self._lock:
            return epoch == self._epoch

    @property
    def epoch(self):
        with self._lock:
            return self._epoch

    def finish_audio(self, epoch, text):
        with self._lock:
            if epoch != self._epoch:
                return False
            self._pending_audio -= 1
            if text.strip():
                self._pending.append(text.strip())
                self._revision += 1
            return True

    def set_holding(self, holding):
        with self._lock:
            if holding != self._holding:
                self._activity += 1
            self._holding = holding

    def begin_flush(self):
        with self._lock:
            if self._flushing:
                return None
            self._flushing = True
            self._activity += 1
            return self._epoch

    def finish_flush(self, epoch, succeeded):
        with self._lock:
            if epoch == self._epoch:
                self._flushing = False
                self._manual = succeeded and bool(self._pending or self._pending_audio)
                return self._manual
            return False

    def next_answer(self, pause_duration, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            if self._pending_audio or self._flushing:
                return None
            if not self._pending:
                self._manual = False
                return None
            manual = self._manual
            if not manual:
                if self._holding or now - self._last_speech < pause_duration:
                    return None
                if self._last_attempt == (self._revision, self._activity):
                    return None
            self._manual = False
            self._last_attempt = (self._revision, self._activity)
            return AnswerRequest(
                self._epoch, self._revision, self._activity,
                "\n".join(self._pending), self._recent_context(), manual,
            )

    def _recent_context(self):
        # Keep complete recent exchanges where possible. Never trim the
        # current scenario to make room for previously answered questions.
        selected = []
        remaining = 12000
        for exchange in reversed(self._history):
            if len(exchange) > remaining:
                if not selected:
                    selected.append(exchange[:remaining] + "\n[Earlier context shortened]")
                break
            selected.append(exchange)
            remaining -= len(exchange)
        return "\n\n".join(reversed(selected))

    def complete_answer(self, request, question, answer):
        """Commit only if no newer speech has made the response stale."""
        with self._lock:
            if (request.epoch != self._epoch
                    or request.revision != self._revision
                    or request.activity != self._activity
                    or self._pending_audio or self._flushing
                    or (self._holding and not request.manual)):
                return False
            self._history.append(
                f"Interviewer: {request.transcript}\n"
                f"Question: {question}\nSuggested answer: {answer}"
            )
            self._pending.clear()
            self._manual = False
            return True

    def clear(self):
        with self._lock:
            self._epoch += 1
            self._pending.clear()
            self._history.clear()
            self._pending_audio = 0
            self._last_attempt = None
            self._manual = False
            self._flushing = False
