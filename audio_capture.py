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
  or when the buffer reaches chunk_duration seconds (hard cap).  This ensures
  answers are generated after the interviewer finishes a complete sentence.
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
    seconds of speech have been collected (hard cap).  This means answers are
    only triggered once the speaker finishes a complete sentence.
    """

    def __init__(self, on_audio_chunk, chunk_duration: int = 15,
                 audio_source: str = "loopback",
                 silence_threshold: float = 800.0,
                 silence_duration: float = 1.5):
        """
        :param on_audio_chunk:    Callable receiving completed audio chunks.
        :param chunk_duration:    Maximum seconds of audio buffered before the
                                  chunk is emitted regardless of VAD state.
        :param audio_source:      "loopback" | "both" | "microphone"
        :param silence_threshold: RMS amplitude below which a frame is treated
                                  as silence (int16 scale, 0–32767).
        :param silence_duration:  Seconds of continuous silence after which the
                                  buffered speech is emitted as a completed chunk.
        """
        self.on_audio_chunk = on_audio_chunk
        self.chunk_duration = chunk_duration
        self.audio_source = audio_source
        self.silence_threshold = silence_threshold
        self.silence_duration = silence_duration

        self.is_recording = False
        self._threads: list = []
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
        if not self._pa:
            print("[Audio] PyAudio not available – audio capture disabled.")
            return

        self.is_recording = True

        use_mic = self.audio_source in ("both", "microphone")
        use_loopback = self.audio_source in ("both", "loopback")

        if use_mic:
            mic = self.get_mic_device()
            if mic:
                t = threading.Thread(
                    target=self._capture_stream,
                    args=(int(mic["index"]),
                          int(mic["defaultSampleRate"]),
                          1,
                          "microphone"),
                    daemon=True,
                )
                self._threads.append(t)
                t.start()
            else:
                print("[Audio] No microphone found – skipping mic stream.")

        if use_loopback:
            lb = self.get_loopback_device()
            if lb:
                channels = min(int(lb["maxInputChannels"]), 2)
                t = threading.Thread(
                    target=self._capture_stream,
                    args=(int(lb["index"]),
                          int(lb["defaultSampleRate"]),
                          channels,
                          "loopback"),
                    daemon=True,
                )
                self._threads.append(t)
                t.start()
            else:
                print("[Audio] No WASAPI loopback device found – "
                      "install pyaudiowpatch and ensure speakers are active.")

    def stop(self):
        self.is_recording = False
        for t in self._threads:
            t.join(timeout=3)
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
                        channels: int, source: str):
        """
        Open a PyAudio stream and collect audio with VAD until stop() is called.

        Frames are buffered while speech is detected (RMS >= silence_threshold).
        When RMS drops below silence_threshold for silence_duration seconds the
        buffer is flushed via the on_audio_chunk callback.  A hard cap of
        chunk_duration seconds prevents the buffer growing without bound.
        """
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

        # Holds speech frames plus any trailing silence frames accumulated
        # after the last spoken frame (both are needed for natural audio output).
        accumulated_frames: list = []
        in_speech = False
        silence_frame_count = 0

        # How many CHUNK_FRAMES make up silence_duration and chunk_duration
        silence_target = max(1, int(sample_rate * self.silence_duration / CHUNK_FRAMES))
        max_frames = max(1, int(sample_rate * self.chunk_duration / CHUNK_FRAMES))

        def _emit():
            if not accumulated_frames:
                return
            audio_bytes = b"".join(accumulated_frames)
            accumulated_frames.clear()
            try:
                self.on_audio_chunk(audio_bytes, sample_rate, channels, source)
            except Exception as cb_exc:
                print(f"[Audio] Callback error: {cb_exc}")

        while self.is_recording:
            try:
                data = stream.read(CHUNK_FRAMES, exception_on_overflow=False)
                rms = _rms(data)

                if rms >= self.silence_threshold:
                    # Active speech — accumulate and reset silence counter
                    in_speech = True
                    silence_frame_count = 0
                    accumulated_frames.append(data)

                    # Hard cap: emit immediately if buffer is full
                    if len(accumulated_frames) >= max_frames:
                        _emit()
                        in_speech = False
                        silence_frame_count = 0
                else:
                    if in_speech:
                        # Silence after speech — keep buffering (preserves
                        # trailing audio) but increment the silence counter.
                        silence_frame_count += 1
                        accumulated_frames.append(data)

                        if silence_frame_count >= silence_target:
                            # Silence long enough: speaker finished sentence
                            _emit()
                            in_speech = False
                            silence_frame_count = 0
                    # else: silence before any speech — discard frame silently

            except Exception as exc:
                print(f"[Audio] {source} read error: {exc}")
                time.sleep(0.1)

        # Flush any remaining buffered speech on stop
        _emit()

        try:
            stream.stop_stream()
            stream.close()
        except Exception:
            pass
