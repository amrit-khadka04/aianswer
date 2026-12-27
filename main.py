"""AI Interview Assistant: audio, transcription, conversation, and overlay."""

import queue
import sys
import threading
import time

from audio_capture import AudioCapture
from config import Config
from conversation import Conversation
from groq_api import GroqAPI, TestGroqAPI, is_substantive_answer
from ui import OverlayWindow, SettingsDialog


class _RecordingSession:
    """Workers keep their own session so Stop/Start cannot revive old work."""

    def __init__(self, api, holding):
        self.api = api
        self.conversation = Conversation(holding)
        self.audio_queue = queue.Queue()
        self.stop = threading.Event()
        self.retry_transcription = threading.Event()
        self.discard_audio = threading.Event()
        self.ingest_lock = threading.Lock()
        self.audio_source = None


class AIInterviewAssistant:
    def __init__(self, test_mode=False):
        self._test_mode = test_mode
        self._launch_test_mode = test_mode
        self._cfg = Config()
        self._running = False
        self._holding_scenario = False
        self._session = None
        self._audio = None
        self._ui_queue = queue.Queue()

        self._window = OverlayWindow(
            config=self._cfg,
            on_start=self._start_recording,
            on_stop=self._stop_recording,
            on_settings=self._show_settings,
            on_test=self._start_test,
            on_hold_scenario=self._hold_scenario,
            on_answer_now=self._answer_now,
            on_clear=self._clear_conversation,
            test_mode=test_mode,
        )
        self._window.after(50, self._drain_ui)

    def _new_api(self):
        if self._test_mode:
            return TestGroqAPI()
        return GroqAPI(
            api_key=self._cfg.get("groq_api_key", ""),
            llm_model=self._cfg.get("llm_model"),
            whisper_model=self._cfg.get("whisper_model"),
        )

    def _accept_source(self, source):
        # In a remote call keep the candidate's microphone out of the prompt.
        # Explicit microphone mode supports an in-person interviewer.
        selected_source = (self._session.audio_source if self._session else None)
        selected_source = selected_source or self._cfg.get("audio_source")
        return (source == "loopback"
                or (source == "microphone"
                    and selected_source == "microphone"))

    def _on_speech_activity(self, source, timestamp):
        session = self._session
        if session and not session.stop.is_set() and self._accept_source(source):
            session.conversation.speech_activity(timestamp)

    def _on_audio_chunk(self, audio_bytes, sample_rate, channels, source):
        session = self._session
        if session and not session.stop.is_set() and self._accept_source(source):
            self._enqueue_audio(session, audio_bytes, sample_rate, channels, source)

    def _enqueue_audio(self, session, audio_bytes, sample_rate, channels, source):
        with session.ingest_lock:
            if session.discard_audio.is_set():
                return
            epoch = session.conversation.receive_audio()
            session.audio_queue.put((epoch, audio_bytes, sample_rate, channels, source))

    def _post_ui(self, session, method, *args, epoch=None):
        # Only Tk's event loop calls widgets; stopped sessions cannot update UI.
        epoch = session.conversation.epoch if epoch is None else epoch
        self._ui_queue.put((session, epoch, method, args))

    def _drain_ui(self):
        for _ in range(100):
            try:
                session, epoch, method, args = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            if (session is self._session and not session.stop.is_set()
                    and session.conversation.audio_is_current(epoch)):
                getattr(self._window, method)(*args)
        self._window.after(50, self._drain_ui)

    def _listening_status(self, session):
        if self._holding_scenario:
            self._post_ui(session, "set_status",
                          "Holding scenario - capturing all details. Press Answer now when ready.",
                          "#fbbf24")
        else:
            self._post_ui(session, "set_status",
                          "Listening - keeping scenario context and waiting for a pause.",
                          "#60a5fa")

    def _worker(self, session):
        """Transcribe continuously, independently of the slower answer request."""
        while not session.stop.is_set():
            try:
                item = session.audio_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            epoch, audio_bytes, sample_rate, channels, source = item
            try:
                failures = 0
                while (not session.stop.is_set()
                       and session.conversation.audio_is_current(epoch)):
                    try:
                        self._post_ui(session, "set_status",
                                      f"Transcribing {source} audio - retaining scenario context.",
                                      "#fbbf24", epoch=epoch)
                        text = session.api.transcribe(audio_bytes, sample_rate, channels)
                    except Exception as exc:
                        failures += 1
                        print(f"[Transcription] {exc}")
                        if failures < 2:
                            session.stop.wait(1.0)
                            continue
                        self._post_ui(
                            session, "show_error",
                            "Transcription failed; audio kept. Press Answer now to retry.",
                            epoch=epoch,
                        )
                        # Keep this chunk and its order instead of answering
                        # from a scenario with missing facts after an API error.
                        while (not session.stop.is_set()
                               and session.conversation.audio_is_current(epoch)
                               and not session.retry_transcription.wait(0.2)):
                            pass
                        session.retry_transcription.clear()
                        failures = 0
                        continue
                    if (not session.stop.is_set()
                            and session.conversation.finish_audio(epoch, text)):
                        if text:
                            self._post_ui(session, "append_transcript", f"[{source}] {text}", epoch=epoch)
                        self._listening_status(session)
                    break
            finally:
                session.audio_queue.task_done()

    def _answer_worker(self, session):
        while not session.stop.wait(0.1):
            # Wait long enough for both the conversational pause and VAD flush.
            pause = max(float(self._cfg.get("answer_pause_duration", 3.0)),
                        float(self._cfg.get("silence_duration", 1.5)) + 0.2)
            request = session.conversation.next_answer(pause)
            if request is None:
                continue
            self._post_ui(session, "set_status", "Generating answer from the full scenario...",
                          "#a78bfa", epoch=request.epoch)
            try:
                question, answer = session.api.get_answer(
                    request.transcript, context=request.context,
                )
                if session.stop.is_set():
                    break
                if (is_substantive_answer(question, answer)
                        and session.conversation.complete_answer(request, question, answer)):
                    self._post_ui(session, "update_display", question, answer, epoch=request.epoch)
                self._listening_status(session)
            except Exception as exc:
                print(f"[Answer] {exc}")
                self._post_ui(session, "show_error",
                              "Answer failed; context kept. Press Answer now to retry.", epoch=request.epoch)

    def _hold_scenario(self, holding):
        self._holding_scenario = holding
        if self._session:
            self._session.conversation.set_holding(holding)
            self._listening_status(self._session)

    def _answer_now(self):
        session = self._session
        if not session or session.stop.is_set():
            return
        if session.discard_audio.is_set():
            return
        epoch = session.conversation.begin_flush()
        if epoch is None:
            return
        session.retry_transcription.set()
        audio = None if self._test_mode else self._audio
        self._post_ui(session, "set_status", "Finishing transcription before answering...",
                      "#fbbf24")

        def flush_and_request():
            succeeded = False
            try:
                succeeded = audio.flush() if audio else True
            except Exception as exc:
                print(f"[Audio flush] {exc}")
            finally:
                requested = session.conversation.finish_flush(epoch, succeeded)
            if not succeeded:
                self._post_ui(session, "show_error",
                              "Audio is still being captured. Press Answer now again after a pause.",
                              epoch=epoch)
            elif not requested:
                self._post_ui(session, "set_status",
                              "No speech captured yet. Let the speaker finish, then try again.",
                              epoch=epoch)

        threading.Thread(target=flush_and_request, daemon=True, name="flush-audio").start()

    def _clear_conversation(self):
        session = self._session
        if not session:
            return
        with session.ingest_lock:
            already_clearing = session.discard_audio.is_set()
            session.discard_audio.set()
            session.conversation.clear()
        session.retry_transcription.set()
        if already_clearing:
            return
        audio = None if self._test_mode else self._audio

        def discard_buffer():
            try:
                while not session.stop.is_set():
                    if audio is None or audio.flush():
                        with session.ingest_lock:
                            session.discard_audio.clear()
                        self._listening_status(session)
                        return
                    self._post_ui(session, "set_status", "Clearing buffered audio; waiting for the device...")
            except Exception as exc:
                print(f"[Clear audio] {exc}")
                self._post_ui(session, "show_error", "Could not clear audio. Stop and Start to resume.")

        threading.Thread(target=discard_buffer, daemon=True, name="clear-audio").start()

    def _configure_audio(self):
        if self._audio is None:
            self._audio = AudioCapture(
                on_audio_chunk=self._on_audio_chunk,
                on_speech_activity=self._on_speech_activity,
            )
        self._audio.chunk_duration = self._cfg.get("chunk_duration", 15)
        self._audio.audio_source = self._cfg.get("audio_source", "loopback")
        self._audio.silence_threshold = self._cfg.get("silence_threshold", 800)
        self._audio.silence_duration = self._cfg.get("silence_duration", 1.5)

    def _start_recording(self):
        if self._running:
            return
        if not self._test_mode:
            self._configure_audio()
            if not self._audio.available:
                self._window._on_stop()
                self._window.show_error(
                    "Audio capture unavailable. Run setup.bat to install pyaudiowpatch."
                )
                return
        session = _RecordingSession(self._new_api(), self._holding_scenario)
        session.audio_source = self._cfg.get("audio_source", "loopback")
        self._session = session
        self._running = True
        threading.Thread(target=self._worker, args=(session,), daemon=True,
                         name="transcription-worker").start()
        threading.Thread(target=self._answer_worker, args=(session,), daemon=True,
                         name="answer-worker").start()
        if self._test_mode:
            self._window.set_status("Local test mode - no audio or network used", "#a78bfa")
            self._schedule_test_question(session, 0)
        else:
            self._audio.start()
            self._listening_status(session)

    def _start_test(self):
        self._test_mode = True
        self._start_recording()

    def _schedule_test_question(self, session, index):
        """Include a scenario whose background spans several audio chunks."""
        samples = [
            ("How have you used Python in a project?", 5000),
            ("How do you handle working with a team?", 5000),
            ("Tell me about a difficult problem you solved.", 5000),
            ("Imagine our checkout service slows down after a release. Orders must not be lost.", 1200),
            ("The database CPU is high and retries are increasing.", 1200),
            ("We cannot take the service offline, and some payments already succeeded.", 1200),
            ("How would you diagnose the problem and safely restore service without losing any orders?", 5000),
        ]
        if session is not self._session or session.stop.is_set() or index >= len(samples):
            return
        text, delay = samples[index]
        session.conversation.speech_activity(time.monotonic())
        self._enqueue_audio(session, text.encode("utf-8"), 16000, 1, "test")
        self._window.after(delay, lambda: self._schedule_test_question(session, index + 1))

    def _stop_recording(self):
        self._running = False
        self._test_mode = getattr(self, "_launch_test_mode", False)
        session, self._session = self._session, None
        if session:
            session.stop.set()
            session.retry_transcription.set()
        if self._audio:
            self._audio.stop()
        if session:
            while True:
                try:
                    session.audio_queue.get_nowait()
                    session.audio_queue.task_done()
                except queue.Empty:
                    break

    def _show_settings(self):
        dialog = SettingsDialog(self._window, self._cfg)
        self._window.wait_window(dialog)
        if dialog.result and self._session:
            self._session.api = self._new_api()
            if not self._test_mode:
                self._configure_audio()

    def run(self):
        if not self._cfg.get("groq_api_key"):
            self._window.after(400, self._show_settings)
        try:
            print("AI Interview Assistant is starting...")
            self._window.mainloop()
        finally:
            self._stop_recording()
            if self._audio:
                self._audio.cleanup()


def main():
    AIInterviewAssistant(test_mode="--test-mode" in sys.argv).run()


if __name__ == "__main__":
    main()
