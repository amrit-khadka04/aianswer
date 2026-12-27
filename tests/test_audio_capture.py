"""Offline capture regressions: fake PCM streams, no audio devices required."""

import queue
import struct
import threading
import time
import types
import unittest
from unittest.mock import patch

import audio_capture


FRAME_SAMPLES = 8
SILENCE = b"\x00\x00" * FRAME_SAMPLES


def speech(amplitude=1200):
    return struct.pack("<8h", *([amplitude] * FRAME_SAMPLES))


class FakeStream:
    def __init__(self, frames=None):
        self.frames = iter(frames) if frames is not None else None
        self.incoming = queue.Queue()
        self.capture = None
        self.closed = threading.Event()
        self.read_started = threading.Event()
        self.read_gate = None

    def read(self, count, exception_on_overflow=False):
        self.read_started.set()
        if self.read_gate is not None:
            self.read_gate.wait(2)
        if self.frames is not None:
            try:
                return next(self.frames)
            except StopIteration:
                self.capture._stop_event.set()
                return SILENCE
        try:
            return self.incoming.get(timeout=0.01)
        except queue.Empty:
            return SILENCE

    def stop_stream(self):
        pass

    def close(self):
        self.closed.set()


class FakePyAudio:
    def __init__(self, streams):
        self.streams = iter(streams)

    def get_default_input_device_info(self):
        return {"index": 0, "defaultSampleRate": FRAME_SAMPLES}

    def open(self, **kwargs):
        return next(self.streams)

    def terminate(self):
        pass


class AudioCaptureTests(unittest.TestCase):
    def make_capture(self, stream, callback, extra_streams=(), **kwargs):
        pa = FakePyAudio([stream, *extra_streams])
        module = types.SimpleNamespace(PyAudio=lambda: pa, paInt16=8)
        for attribute, value in (("_pa_module", module),
                                 ("CHUNK_FRAMES", FRAME_SAMPLES)):
            patcher = patch.object(audio_capture, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        capture = audio_capture.AudioCapture(
            callback, audio_source="microphone", **kwargs
        )
        stream.capture = capture
        self.addCleanup(capture.cleanup)
        return capture

    def capture_frames(self, frames, **kwargs):
        stream = FakeStream(frames)
        chunks = []
        activity = []
        capture = self.make_capture(
            stream, lambda *chunk: chunks.append(chunk),
            on_speech_activity=lambda *event: activity.append(event), **kwargs
        )
        capture.start()
        self.assertTrue(stream.closed.wait(1), "Capture thread did not finish")
        return chunks, activity

    def test_continuous_scenario_preserves_every_speech_frame_across_caps(self):
        frames = [speech(1200 + number) for number in range(10)]
        chunks, activity = self.capture_frames(
            frames, chunk_duration=3, silence_duration=2
        )
        self.assertEqual([len(chunk[0]) // len(SILENCE) for chunk in chunks],
                         [3, 3, 3, 1])
        self.assertEqual(b"".join(chunk[0] for chunk in chunks), b"".join(frames))
        self.assertTrue(all(chunk[1:] == (FRAME_SAMPLES, 1, "microphone")
                            for chunk in chunks))
        self.assertEqual(len(activity), len(frames))
        self.assertTrue(all(source == "microphone" for source, _ in activity))
        self.assertEqual([stamp for _, stamp in activity],
                         sorted(stamp for _, stamp in activity))
        self.assertLessEqual(activity[-1][1], time.monotonic())

    def test_hard_cap_applies_during_trailing_silence(self):
        chunks, activity = self.capture_frames(
            [speech(), speech()] + [SILENCE] * 10,
            chunk_duration=3, silence_duration=8,
        )
        self.assertEqual([chunk[0] for chunk in chunks],
                         [speech() + speech() + SILENCE])
        self.assertEqual(len(activity), 2)

    def test_vad_state_survives_hard_cap_and_short_pause(self):
        chunks, _ = self.capture_frames(
            [speech()] * 3 + [SILENCE] * 2 + [speech(1400)] + [SILENCE] * 3,
            chunk_duration=3, silence_duration=3,
        )
        self.assertEqual([chunk[0] for chunk in chunks],
                         [speech() * 3, SILENCE * 2 + speech(1400)])

    def test_silence_flushes_each_utterance_and_leading_silence_is_ignored(self):
        chunks, _ = self.capture_frames(
            [SILENCE, speech(), speech()] + [SILENCE] * 4
            + [speech(1500)] + [SILENCE] * 3,
            chunk_duration=20, silence_duration=3,
        )
        self.assertEqual([chunk[0] for chunk in chunks],
                         [speech() * 2 + SILENCE * 3, speech(1500) + SILENCE * 3])

    def test_only_silence_produces_no_transcription_or_activity(self):
        chunks, activity = self.capture_frames(
            [SILENCE] * 10, chunk_duration=3, silence_duration=2
        )
        self.assertEqual(chunks, [])
        self.assertEqual(activity, [])

    def test_manual_flush_waits_until_chunk_callback_finishes(self):
        stream = FakeStream()
        speech_seen = threading.Event()
        callback_entered = threading.Event()
        release_callback = threading.Event()
        flush_finished = threading.Event()
        chunks = []
        result = []

        def callback(*chunk):
            callback_entered.set()
            release_callback.wait(2)
            chunks.append(chunk)

        capture = self.make_capture(
            stream, callback, chunk_duration=1000, silence_duration=1000,
            on_speech_activity=lambda *_: speech_seen.set(),
        )
        self.addCleanup(release_callback.set)
        capture.start()
        stream.incoming.put(speech())
        self.assertTrue(speech_seen.wait(1))

        def request_flush():
            result.append(capture.flush())
            flush_finished.set()

        worker = threading.Thread(target=request_flush, daemon=True)
        worker.start()
        self.assertTrue(callback_entered.wait(1))
        self.assertFalse(flush_finished.wait(0.03))
        release_callback.set()
        self.assertTrue(flush_finished.wait(1))
        worker.join(1)
        self.assertEqual(result, [True])
        self.assertEqual(len(chunks), 1)
        self.assertTrue(chunks[0][0].startswith(speech()))
        self.assertTrue(capture.is_recording)

    def test_flush_has_bounded_timeout_for_a_stalled_device(self):
        stream = FakeStream()
        stream.read_gate = threading.Event()
        capture = self.make_capture(stream, lambda *_: None)
        self.addCleanup(stream.read_gate.set)
        capture.start()
        self.assertTrue(stream.read_started.wait(1))
        started = time.monotonic()
        self.assertFalse(capture.flush(timeout=0.03))
        self.assertLess(time.monotonic() - started, 0.5)
        stream.read_gate.set()
        self.assertTrue(capture.flush())

    def test_flush_without_active_streams_succeeds(self):
        capture = self.make_capture(FakeStream(), lambda *_: None)
        self.assertTrue(capture.flush(timeout=0))

    def test_restart_cannot_revive_an_old_blocked_capture_thread(self):
        old_stream = FakeStream()
        old_stream.read_gate = threading.Event()
        new_stream = FakeStream()
        activity = []
        speech_seen = threading.Event()

        def on_activity(*event):
            activity.append(event)
            speech_seen.set()

        capture = self.make_capture(
            old_stream, lambda *_: None, extra_streams=(new_stream,),
            on_speech_activity=on_activity,
        )
        new_stream.capture = capture
        self.addCleanup(old_stream.read_gate.set)
        capture.start()
        self.assertTrue(old_stream.read_started.wait(1))
        old_thread = capture._threads[0]
        # Simulate a device read that outlives stop()'s bounded join.
        with patch.object(old_thread, "join"):
            capture.stop()
        capture.start()
        old_stream.incoming.put(speech())
        old_stream.read_gate.set()
        self.assertTrue(old_stream.closed.wait(1))
        old_thread.join(1)
        new_stream.incoming.put(speech())
        self.assertTrue(speech_seen.wait(1))
        self.assertEqual(len(activity), 1)
        self.assertTrue(capture.is_recording)

    def test_old_buffered_speech_is_discarded_after_restart(self):
        read_blocked = threading.Event()
        release_read = threading.Event()

        def old_frames():
            yield speech()
            read_blocked.set()
            release_read.wait(2)
            yield speech(1400)

        old_stream = FakeStream(old_frames())
        new_stream = FakeStream()
        chunks = []
        capture = self.make_capture(
            old_stream, lambda *chunk: chunks.append(chunk),
            extra_streams=(new_stream,), chunk_duration=20,
        )
        new_stream.capture = capture
        self.addCleanup(release_read.set)
        capture.start()
        self.assertTrue(read_blocked.wait(1))
        old_thread = capture._threads[0]
        with patch.object(old_thread, "join"):
            capture.stop()
        capture.start()
        release_read.set()
        self.assertTrue(old_stream.closed.wait(1))
        old_thread.join(1)
        self.assertEqual(chunks, [])
        self.assertTrue(capture.is_recording)

    def test_chunk_duration_changes_apply_during_capture(self):
        def frames():
            yield speech()
            capture.chunk_duration = 2
            yield speech(1300)
            yield speech(1400)

        stream = FakeStream(frames())
        chunks = []
        capture = self.make_capture(
            stream, lambda *chunk: chunks.append(chunk), chunk_duration=20,
        )
        capture.start()
        self.assertTrue(stream.closed.wait(1))
        self.assertEqual([chunk[0] for chunk in chunks],
                         [speech() + speech(1300), speech(1400)])

    def test_silence_duration_changes_apply_during_capture(self):
        def frames():
            yield speech()
            yield SILENCE
            capture.silence_duration = 2
            yield SILENCE
            yield speech(1400)

        stream = FakeStream(frames())
        chunks = []
        capture = self.make_capture(
            stream, lambda *chunk: chunks.append(chunk),
            chunk_duration=20, silence_duration=8,
        )
        capture.start()
        self.assertTrue(stream.closed.wait(1))
        self.assertEqual([chunk[0] for chunk in chunks],
                         [speech() + SILENCE * 2, speech(1400)])


if __name__ == "__main__":
    unittest.main()
