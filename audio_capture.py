"""
Audio capture module.

Supports two streams:
  1. Microphone input  – captures the local user's speech.
  2. WASAPI loopback   – captures all system audio output (interviewer's voice
                         through speakers/headphones in a remote call).

Requires pyaudiowpatch for loopback support on Windows.
Falls back to microphone-only if pyaudiowpatch is unavailable.

Voice Activity Detection (VAD):
  Each stream uses RMS-based silence detection.  Audio is buffered while the
  speaker is talking and the accumulated chunk is fired only once a period of
  silence (silence_duration seconds of RMS below silence_threshold) is detected,
  or when the buffer reaches chunk_duration seconds (hard cap). These chunks
  are transcription units; a complete scenario may span several chunks.
"""

import math
import struct
import threading
import time

# Try pyaudiowpatch first (required for WASAPI loopback on Windows)
try:
    import pyaudiowpatch as _pa_module
    _HAS_LOOPBACK = True
except ImportError:
    try:
        import pyaudio as _pa_module          # type: ignore
        _HAS_LOOPBACK = False
    except ImportError:
        _pa_module = None                     # type: ignore
        _HAS_LOOPBACK = False

CHUNK_FRAMES = 1024   # frames per read call


class _StreamControl:
    """Capture-thread state; pending flush requests use AudioCapture's lock."""

    def __init__(self, stop_event):
        self.stop_event = stop_event
        self.flush_requests = []


def _rms(data: bytes) -> float:
    """Return the RMS amplitude of a raw int16 PCM audio chunk."""
    count = len(data) // 2
    if count == 0:
        return 0.0
    shorts = struct.unpack_from(f"<{count}h", data)
    mean_sq = sum(s * s for s in shorts) / count
    return math.sqrt(mean_sq)


class AudioCapture:
    """
    Dual-stream audio capture (microphone + WASAPI loopback) with VAD.

    Callback signature:
        on_audio_chunk(audio_bytes: bytes, sample_rate: int,
                       channels: int, source: str)

    Audio is accumulated until a period of silence (silence_duration seconds
    of RMS below silence_threshold) is detected, or until chunk_duration
    seconds of audio have been collected (hard cap). A hard-cap chunk may end
    in the middle of a scenario; callers should collect its transcription and
    use on_speech_activity to decide when the complete question is ready.
    """

    def __init__(self, on_audio_chunk, chunk_duration: int = 15,
                 audio_source: str = "loopback",
                 silence_threshold: float = 800.0,
                 silence_duration: float = 1.5,
                 on_speech_activity=None):
        """
        :param on_audio_chunk:    Callable receiving completed audio chunks.
        :param chunk_duration:    Maximum seconds of audio buffered before the
                                  chunk is emitted regardless of VAD state.
        :param audio_source:      "loopback" | "both" | "microphone"
        :param silence_threshold: RMS amplitude below which a frame is treated
                                  as silence (int16 scale, 0–32767).
        :param silence_duration:  Seconds of continuous silence after which the
                                  buffered speech is emitted as a completed chunk.
        :param on_speech_activity: Optional callback(source, monotonic_timestamp)
                                  for every frame containing speech.
        """
        self.on_audio_chunk = on_audio_chunk
        self.chunk_duration = chunk_duration
        self.audio_source = audio_source
        self.silence_threshold = silence_threshold
        self.silence_duration = silence_duration
        self.on_speech_activity = on_speech_activity

        self.is_recording = False
        self._threads: list = []
        self._stop_event = threading.Event()
        self._lifecycle_lock = threading.RLock()
        self._flush_lock = threading.Lock()
        self._streams = set()
        self._pa = _pa_module.PyAudio() if _pa_module else None

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def available(self) -> bool:
        return self._pa is not None

    @property
    def loopback_available(self) -> bool:
        return _HAS_LOOPBACK and self._pa is not None

    # ------------------------------------------------------------------
    # Device discovery
    # ------------------------------------------------------------------

    def get_mic_device(self):
        """Return info dict for the default microphone, or None."""
        if not self._pa:
            return None
        try:
            return self._pa.get_default_input_device_info()
        except Exception as exc:
            print(f"[Audio] Microphone not found: {exc}")
            return None

    def get_loopback_device(self):
        """
        Return info dict for the WASAPI loopback device that mirrors the
        default speakers, or None.
        """
        if not self._pa or not _HAS_LOOPBACK:
            return None
        try:
            wasapi_info = self._pa.get_host_api_info_by_type(_pa_module.paWASAPI)
            default_output = self._pa.get_device_info_by_index(
                wasapi_info["defaultOutputDevice"]
            )
            # The loopback device has the same name but isLoopbackDevice == True
            if default_output.get("isLoopbackDevice", False):
                return default_output
            for loopback in self._pa.get_loopback_device_info_generator():
                if default_output["name"] in loopback["name"]:
                    return loopback
        except Exception as exc:
            print(f"[Audio] Loopback device not found: {exc}")
        return None

    # ------------------------------------------------------------------
    # Start / stop
    # ------------------------------------------------------------------

    def start(self):
        with self._lifecycle_lock:
            if self.is_recording:
                return
            self._start()

    def _start(self):
        if not self._pa:
            print("[Audio] PyAudio not available – audio capture disabled.")
            return

        self.is_recording = True
        # A slow old stream must not resume when another session starts.
        with self._flush_lock:
            self._stop_event = threading.Event()

        use_mic = self.audio_source in ("both", "microphone")
        use_loopback = self.audio_source in ("both", "loopback")

        if use_mic:
            mic = self.get_mic_device()
            if mic:
                self._start_stream(int(mic["index"]),
                                   int(mic["defaultSampleRate"]),
                                   1, "microphone")
            else:
                print("[Audio] No microphone found – skipping mic stream.")

        if use_loopback:
            lb = self.get_loopback_device()
            if lb:
                channels = min(int(lb["maxInputChannels"]), 2)
                self._start_stream(int(lb["index"]),
                                   int(lb["defaultSampleRate"]),
                                   channels, "loopback")
            else:
                print("[Audio] No WASAPI loopback device found – "
                      "install pyaudiowpatch and ensure speakers are active.")

    def _start_stream(self, device_index, sample_rate, channels, source):
        control = _StreamControl(self._stop_event)
        # Register before launch so flush() includes a device still opening.
        with self._flush_lock:
            self._streams.add(control)
        thread = threading.Thread(
            target=self._capture_stream,
            args=(device_index, sample_rate, channels, source, control),
            daemon=True,
        )
        self._threads.append(thread)
        thread.start()

    def flush(self, timeout: float = 1.0) -> bool:
        """Emit buffered speech and wait for chunk callbacks to finish.

        Call from a worker thread: this may block for up to timeout seconds.
        False means a stream did not acknowledge before the deadline (such as
        a stalled device read). Its request still runs if the stream resumes.
        """
        acknowledgements = []
        with self._flush_lock:
            for control in self._streams:
                if control.stop_event is not self._stop_event:
                    continue
                acknowledged = threading.Event()
                control.flush_requests.append(acknowledged)
                acknowledgements.append(acknowledged)
        deadline = time.monotonic() + max(0.0, timeout)
        for acknowledged in acknowledgements:
            if not acknowledged.wait(max(0.0, deadline - time.monotonic())):
                return False
        return True

    def stop(self):
        with self._lifecycle_lock:
            self.is_recording = False
            self._stop_event.set()
            for thread in self._threads:
                if thread is not threading.current_thread():
                    thread.join(timeout=3)
            self._threads.clear()

    def cleanup(self):
        self.stop()
        if self._pa:
            try:
                self._pa.terminate()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Internal capture loop
    # ------------------------------------------------------------------

    def _capture_stream(self, device_index: int, sample_rate: int,
                        channels: int, source: str, control):
        """
        Open a PyAudio stream and collect audio with VAD until stop() is called.

        Frames are buffered while speech is detected (RMS >= silence_threshold).
        When RMS drops below silence_threshold for silence_duration seconds the
        buffer is flushed via the on_audio_chunk callback.  A hard cap of
        chunk_duration seconds prevents the buffer growing without bound.
        """
        # Holds speech frames plus any trailing silence frames accumulated
        # after the last spoken frame (both are needed for natural audio output).
        accumulated_frames: list = []
        buffered_speech = False
        in_speech = False
        silence_frame_count = 0

        def _emit():
            nonlocal buffered_speech
            if not accumulated_frames:
                return
            audio_bytes = b"".join(accumulated_frames)
            accumulated_frames.clear()
            contains_speech = buffered_speech
            buffered_speech = False
            # An old device may finish its blocked read after a new session
            # starts. Its final buffer must not enter the new conversation.
            if not contains_speech or control.stop_event is not self._stop_event:
                return
            try:
                self.on_audio_chunk(audio_bytes, sample_rate, channels, source)
            except Exception as cb_exc:
                print(f"[Audio] Callback error: {cb_exc}")

        def _flush_requested():
            with self._flush_lock:
                requests = control.flush_requests[:]
                control.flush_requests.clear()
            if requests:
                _emit()
                # The callback has returned: transcription is queued before
                # flush() can report completion to the controller.
                for acknowledged in requests:
                    acknowledged.set()

        stream = None
        try:
            try:
                stream = self._pa.open(
                    format=_pa_module.paInt16,
                    channels=channels,
                    rate=sample_rate,
                    input=True,
                    input_device_index=device_index,
                    frames_per_buffer=CHUNK_FRAMES,
                )
            except Exception as exc:
                print(f"[Audio] Failed to open {source} stream: {exc}")
                return

            while not control.stop_event.is_set():
                _flush_requested()
                try:
                    data = stream.read(CHUNK_FRAMES, exception_on_overflow=False)
                    if control.stop_event.is_set():
                        break
                    rms = _rms(data)
                    # Settings apply to the next frame without restarting a
                    # device or discarding the scenario already in progress.
                    silence_target = max(
                        1, int(sample_rate * self.silence_duration / CHUNK_FRAMES)
                    )
                    max_frames = max(
                        1, int(sample_rate * self.chunk_duration / CHUNK_FRAMES)
                    )

                    if rms >= self.silence_threshold:
                        in_speech = True
                        buffered_speech = True
                        silence_frame_count = 0
                        if self.on_speech_activity:
                            try:
                                self.on_speech_activity(source, time.monotonic())
                            except Exception as exc:
                                print(f"[Audio] Activity callback error: {exc}")
                    elif in_speech:
                        silence_frame_count += 1

                    if in_speech:
                        accumulated_frames.append(data)
                        # Bound trailing silence too, and preserve VAD state
                        # across chunks belonging to one long scenario.
                        if len(accumulated_frames) >= max_frames:
                            _emit()
                        if silence_frame_count >= silence_target:
                            _emit()
                            in_speech = False
                            silence_frame_count = 0
                    _flush_requested()
                except Exception as exc:
                    print(f"[Audio] {source} read error: {exc}")
                    control.stop_event.wait(0.1)
        finally:
            _emit()
            with self._flush_lock:
                self._streams.discard(control)
                requests = control.flush_requests[:]
                control.flush_requests.clear()
            for acknowledged in requests:
                acknowledged.set()
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
