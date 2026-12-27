"""Exercise worker coordination without creating Tk, audio devices, or API clients."""

import queue
import threading
import time
import unittest

from main import AIInterviewAssistant, _RecordingSession


class FakeWindow:
    def __init__(self):
        self.transcripts = []
        self.displays = []
        self.errors = []
        self.statuses = []

    def after(self, _delay, _callback):
        # Tests explicitly drain UI work; no real Tk event loop is needed.
        pass

    def append_transcript(self, text):
        self.transcripts.append(text)

    def update_display(self, question, answer):
        self.displays.append((question, answer))

    def show_error(self, message):
        self.errors.append(message)

    def set_status(self, *args):
        self.statuses.append(args)


class FakeAudio:
    def __init__(self):
        self.stopped = False
        self.flush_calls = 0

    def flush(self):
        self.flush_calls += 1
        return True

    def stop(self):
        self.stopped = True


class FakeAPI:
    def __init__(self, answer=None, transcribe=None):
        self.answer_callback = answer
        self.transcribe_callback = transcribe
        self.answer_calls = []
        self.transcription_calls = []
        self.answer_started = threading.Event()

    def transcribe(self, audio_bytes, sample_rate, channels):
        self.transcription_calls.append(audio_bytes)
        if self.transcribe_callback:
            return self.transcribe_callback(audio_bytes, sample_rate, channels)
        return audio_bytes.decode("utf-8")

    def get_answer(self, transcript, context=""):
        self.answer_calls.append((transcript, context))
        self.answer_started.set()
        if self.answer_callback:
            return self.answer_callback(transcript, context)
        return "How would you recover service?", "I would protect orders and validate recovery."


class ObservedUIQueue(queue.Queue):
    def __init__(self):
        super().__init__()
        self.observed = queue.Queue()

    def put(self, item, block=True, timeout=None):
        super().put(item, block=block, timeout=timeout)
        self.observed.put(item)


class ControllerWorkerTests(unittest.TestCase):
    TIMEOUT = 4.0

    def setUp(self):
        # Avoid __init__: it creates user config and the actual overlay window.
        self.app = AIInterviewAssistant.__new__(AIInterviewAssistant)
        self.app._cfg = {
            "audio_source": "loopback",
            "answer_pause_duration": 0.0,
            "silence_duration": 0.0,
        }
        self.app._window = FakeWindow()
        self.app._audio = FakeAudio()
        self.app._ui_queue = ObservedUIQueue()
        self.app._test_mode = False
        self.app._launch_test_mode = False
        self.app._running = True
        self.app._holding_scenario = False
        self.app._session = None
        self.sessions = []
        self.threads = []
        self.gates = []

    def tearDown(self):
        for session in self.sessions:
            session.stop.set()
            session.retry_transcription.set()
        for gate in self.gates:
            gate.set()
        for thread in self.threads:
            thread.join(timeout=self.TIMEOUT)
            self.assertFalse(thread.is_alive(), f"Worker did not stop: {thread.name}")

    def gate(self):
        event = threading.Event()
        self.gates.append(event)
        return event

    def wait_for(self, event, message="Expected worker event did not arrive"):
        self.assertTrue(event.wait(self.TIMEOUT), message)

    def session(self, api, holding=False):
        session = _RecordingSession(api, holding)
        self.sessions.append(session)
        self.app._session = session
        self.app._holding_scenario = holding
        return session

    def worker(self, method, session):
        thread = threading.Thread(target=method, args=(session,), daemon=True)
        self.threads.append(thread)
        thread.start()
        return thread

    def enqueue(self, session, text):
        self.app._enqueue_audio(session, text.encode("utf-8"), 16000, 1, "loopback")

    def wait_ui(self, method, session=None):
        deadline = time.monotonic() + self.TIMEOUT
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.fail(f"No {method} UI update arrived")
            try:
                event_session, _epoch, event_method, args = self.app._ui_queue.observed.get(
                    timeout=remaining
                )
            except queue.Empty:
                self.fail(f"No {method} UI update arrived")
            if event_method == method and (session is None or event_session is session):
                return args

    def test_slow_answer_does_not_block_transcription_and_stale_answer_is_replaced(self):
        first_answer_started = threading.Event()
        second_answer_started = threading.Event()
        release_first = self.gate()
        release_second = self.gate()

        def answer(_transcript, _context):
            if len(api.answer_calls) == 1:
                first_answer_started.set()
                if not release_first.wait(self.TIMEOUT):
                    raise RuntimeError("First answer was not released")
                return "Old question?", "This answer lacks the new constraint."
            second_answer_started.set()
            if not release_second.wait(self.TIMEOUT):
                raise RuntimeError("Second answer was not released")
            return "How would you recover without losing orders?", "I would first protect orders."

        api = FakeAPI(answer=answer)
        session = self.session(api)
        self.worker(self.app._worker, session)
        self.worker(self.app._answer_worker, session)
        self.enqueue(session, "Imagine checkout is slow. How would you recover?")
        self.wait_for(first_answer_started)

        self.enqueue(session, "Orders must not be lost, and some payments already succeeded.")
        # The second transcript must arrive while the first answer is still blocked.
        while True:
            args = self.wait_ui("append_transcript", session)
            if "Orders must not be lost" in args[0]:
                break
        self.assertFalse(release_first.is_set())
        self.assertEqual(len(api.transcription_calls), 2)

        release_first.set()
        self.wait_for(second_answer_started)
        self.app._drain_ui()
        self.assertEqual(self.app._window.displays, [], "The stale answer reached the overlay")
        self.assertEqual(api.answer_calls[1], (
            "Imagine checkout is slow. How would you recover?\n"
            "Orders must not be lost, and some payments already succeeded.",
            "",
        ))

        release_second.set()
        self.wait_ui("update_display", session)
        self.app._drain_ui()
        self.assertEqual(self.app._window.displays, [
            ("How would you recover without losing orders?", "I would first protect orders.")
        ])

    def test_answer_now_waits_for_audio_flush_and_all_transcription(self):
        flush_started = threading.Event()
        flush_finished = threading.Event()
        final_transcription_started = threading.Event()
        release_flush_audio = self.gate()
        release_flush_finish = self.gate()
        release_transcription = self.gate()

        def transcribe(audio_bytes, _sample_rate, _channels):
            if audio_bytes == b"How would you restore service?":
                final_transcription_started.set()
                if not release_transcription.wait(self.TIMEOUT):
                    raise RuntimeError("Final transcription was not released")
            return audio_bytes.decode("utf-8")

        api = FakeAPI(transcribe=transcribe)
        session = self.session(api, holding=True)
        original_finish_flush = session.conversation.finish_flush

        def finish_flush(epoch, succeeded):
            original_finish_flush(epoch, succeeded)
            flush_finished.set()

        session.conversation.finish_flush = finish_flush

        def flush():
            flush_started.set()
            if not release_flush_audio.wait(self.TIMEOUT):
                return False
            self.enqueue(session, "How would you restore service?")
            return release_flush_finish.wait(self.TIMEOUT)

        self.app._audio.flush = flush
        self.worker(self.app._worker, session)
        self.worker(self.app._answer_worker, session)
        self.enqueue(session, "Checkout must remain online and orders must not be lost.")
        self.wait_ui("append_transcript", session)

        self.app._answer_now()
        self.wait_for(flush_started)
        self.assertFalse(api.answer_started.wait(0.05), "Answer started before capture was flushed")
        release_flush_audio.set()
        self.wait_for(final_transcription_started)
        release_flush_finish.set()
        self.wait_for(flush_finished)
        self.assertFalse(api.answer_started.wait(0.05), "Answer started with transcription pending")

        release_transcription.set()
        self.wait_ui("update_display", session)
        self.assertEqual(api.answer_calls, [(
            "Checkout must remain online and orders must not be lost.\n"
            "How would you restore service?",
            "",
        )])
        self.assertTrue(self.app._holding_scenario, "Answer now should preserve Hold scenario mode")

    def test_stop_suppresses_late_work_and_new_session_has_independent_context(self):
        old_answer_started = threading.Event()
        old_transcription_started = threading.Event()
        release_old_answer = self.gate()
        release_old_transcription = self.gate()

        def old_answer(_transcript, _context):
            old_answer_started.set()
            release_old_answer.wait(self.TIMEOUT)
            return "Old question?", "Old answer."

        def old_transcribe(audio_bytes, _sample_rate, _channels):
            if audio_bytes == b"Late old scenario detail.":
                old_transcription_started.set()
                release_old_transcription.wait(self.TIMEOUT)
            return audio_bytes.decode("utf-8")

        old_api = FakeAPI(answer=old_answer, transcribe=old_transcribe)
        old_session = self.session(old_api)
        old_transcriber = self.worker(self.app._worker, old_session)
        old_answerer = self.worker(self.app._answer_worker, old_session)
        self.enqueue(old_session, "How would you handle the old scenario?")
        self.wait_for(old_answer_started)
        self.enqueue(old_session, "Late old scenario detail.")
        self.wait_for(old_transcription_started)

        self.app._stop_recording()
        self.assertTrue(old_session.stop.is_set())
        self.assertTrue(self.app._audio.stopped)
        self.assertIsNone(self.app._session)

        new_api = FakeAPI()
        new_session = self.session(new_api)
        self.app._running = True
        self.worker(self.app._worker, new_session)
        self.worker(self.app._answer_worker, new_session)
        self.enqueue(new_session, "How would you handle the new scenario?")
        self.wait_ui("update_display", new_session)

        release_old_answer.set()
        release_old_transcription.set()
        old_transcriber.join(self.TIMEOUT)
        old_answerer.join(self.TIMEOUT)
        self.assertFalse(old_transcriber.is_alive())
        self.assertFalse(old_answerer.is_alive())
        self.app._drain_ui()
        self.assertEqual(new_api.answer_calls, [("How would you handle the new scenario?", "")])
        self.assertEqual(self.app._window.transcripts, [
            "[loopback] How would you handle the new scenario?"
        ])
        self.assertEqual(self.app._window.displays, [
            ("How would you recover service?", "I would protect orders and validate recovery.")
        ])

    def test_failed_transcription_keeps_audio_and_order_until_answer_now_retry(self):
        def transcribe(audio_bytes, _sample_rate, _channels):
            if len(api.transcription_calls) <= 2:
                raise RuntimeError("Temporary transcription failure")
            return audio_bytes.decode("utf-8")

        api = FakeAPI(transcribe=transcribe)
        session = self.session(api)
        self.enqueue(session, "The payment has already succeeded.")
        self.enqueue(session, "How would you safely retry the order?")
        self.worker(self.app._worker, session)
        self.worker(self.app._answer_worker, session)

        message, = self.wait_ui("show_error", session)
        self.assertIn("audio kept", message)
        self.assertFalse(api.answer_started.wait(0.05))
        self.assertEqual(api.transcription_calls, [
            b"The payment has already succeeded.",
            b"The payment has already succeeded.",
        ])

        self.app._answer_now()
        self.wait_ui("update_display", session)
        self.assertEqual(api.transcription_calls, [
            b"The payment has already succeeded.",
            b"The payment has already succeeded.",
            b"The payment has already succeeded.",
            b"How would you safely retry the order?",
        ])
        self.assertEqual(api.answer_calls, [(
            "The payment has already succeeded.\nHow would you safely retry the order?", ""
        )])

    def test_clear_discards_buffered_audio_and_late_ui_before_accepting_new_scenario(self):
        old_transcription_started = threading.Event()
        flush_started = threading.Event()
        release_old_transcription = self.gate()
        release_clear_flush = self.gate()

        def transcribe(audio_bytes, _sample_rate, _channels):
            if audio_bytes == b"Old scenario still being transcribed.":
                old_transcription_started.set()
                release_old_transcription.wait(self.TIMEOUT)
            return audio_bytes.decode("utf-8")

        api = FakeAPI(transcribe=transcribe)
        session = self.session(api)
        self.worker(self.app._worker, session)
        self.worker(self.app._answer_worker, session)
        self.enqueue(session, "Old scenario still being transcribed.")
        self.wait_for(old_transcription_started)
        old_epoch = session.conversation.epoch
        self.app._post_ui(session, "append_transcript", "Old queued transcript.")
        self.app._post_ui(session, "update_display", "Old question?", "Old queued answer.")

        def flush():
            # Device flush emits the old buffer synchronously into the callback.
            self.app._on_audio_chunk(b"Old device buffer.", 16000, 1, "loopback")
            flush_started.set()
            return release_clear_flush.wait(self.TIMEOUT)

        self.app._audio.flush = flush
        self.app._clear_conversation()
        self.wait_for(flush_started)
        self.assertTrue(session.discard_audio.is_set())
        self.app._on_audio_chunk(b"Audio while clearing.", 16000, 1, "loopback")
        self.assertTrue(session.audio_queue.empty())
        self.app._post_ui(session, "show_error", "Late old error.", epoch=old_epoch)
        self.app._drain_ui()
        self.assertEqual(self.app._window.transcripts, [])
        self.assertEqual(self.app._window.displays, [])
        self.assertEqual(self.app._window.errors, [])

        release_old_transcription.set()
        release_clear_flush.set()
        while True:
            args = self.wait_ui("set_status", session)
            if args[0].startswith("Listening -"):
                break
        self.assertFalse(session.discard_audio.is_set())
        self.enqueue(session, "How would you recover the new scenario?")
        self.wait_ui("update_display", session)
        self.app._drain_ui()
        self.assertEqual(api.transcription_calls, [
            b"Old scenario still being transcribed.",
            b"How would you recover the new scenario?",
        ])
        self.assertEqual(api.answer_calls, [("How would you recover the new scenario?", "")])
        self.assertEqual(self.app._window.transcripts, [
            "[loopback] How would you recover the new scenario?"
        ])

    def test_failed_answer_keeps_pending_scenario_for_manual_retry(self):
        def answer(_transcript, _context):
            if len(api.answer_calls) == 1:
                raise RuntimeError("Temporary answer failure")
            return "How would you safely retry?", "I would first check payment state."

        api = FakeAPI(answer=answer)
        session = self.session(api)
        self.worker(self.app._worker, session)
        self.worker(self.app._answer_worker, session)
        transcript = "The payment succeeded. How would you safely retry?"
        self.enqueue(session, transcript)
        message, = self.wait_ui("show_error", session)
        self.assertIn("context kept", message)

        self.app._answer_now()
        self.wait_ui("update_display", session)
        self.assertEqual(api.answer_calls, [(transcript, ""), (transcript, "")])

    def test_microphone_mode_accepts_interviewer_audio_and_activity(self):
        self.app._cfg["audio_source"] = "microphone"
        session = self.session(FakeAPI())
        activity = []
        session.conversation.speech_activity = activity.append

        self.app._on_speech_activity("microphone", 123.0)
        self.app._on_audio_chunk(b"In-person interviewer scenario.", 16000, 1, "microphone")

        self.assertEqual(activity, [123.0])
        _, audio, _, _, source = session.audio_queue.get_nowait()
        session.audio_queue.task_done()
        self.assertEqual((audio, source), (b"In-person interviewer scenario.", "microphone"))
        self.assertTrue(session.audio_queue.empty())

    def test_both_mode_keeps_loopback_and_ignores_candidate_microphone(self):
        self.app._cfg["audio_source"] = "both"
        session = self.session(FakeAPI())
        activity = []
        session.conversation.speech_activity = activity.append

        self.app._on_speech_activity("microphone", 123.0)
        self.app._on_audio_chunk(b"Candidate reply.", 16000, 1, "microphone")
        self.app._on_speech_activity("loopback", 456.0)
        self.app._on_audio_chunk(b"Interviewer scenario.", 16000, 1, "loopback")

        self.assertEqual(activity, [456.0])
        _, audio, _, _, source = session.audio_queue.get_nowait()
        session.audio_queue.task_done()
        self.assertEqual((audio, source), (b"Interviewer scenario.", "loopback"))
        self.assertTrue(session.audio_queue.empty())


if __name__ == "__main__":
    unittest.main()
