"""
Audio capture module.

Supports two streams:
  1. Microphone input  – captures the local user's speech.
  2. WASAPI loopback   – captures all system audio output (interviewer's voice
                         through speakers/headphones in a remote call).

Requires pyaudiowpatch for loopback support on Windows.
Falls back to microphone-only if pyaudiowpatch is unavailable.
"""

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


class AudioCapture:
    """
    Dual-stream audio capture (microphone + WASAPI loopback).

    Callback signature:
        on_audio_chunk(audio_bytes: bytes, sample_rate: int,
                       channels: int, source: str)
    """

    def __init__(self, on_audio_chunk, chunk_duration: int = 5,
                 audio_source: str = "both"):
        """
        :param on_audio_chunk:  Callable receiving completed audio chunks.
        :param chunk_duration:  Seconds of audio collected before callback fires.
        :param audio_source:    "both" | "microphone" | "loopback"
        """
        self.on_audio_chunk = on_audio_chunk
        self.chunk_duration = chunk_duration
        self.audio_source = audio_source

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
        """Open a PyAudio stream and collect audio until stop() is called."""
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

        frames = []
        # How many CHUNK_FRAMES batches make one chunk_duration seconds
        target_count = max(1, int(sample_rate * self.chunk_duration / CHUNK_FRAMES))

        while self.is_recording:
            try:
                data = stream.read(CHUNK_FRAMES, exception_on_overflow=False)
                frames.append(data)
                if len(frames) >= target_count:
                    audio_bytes = b"".join(frames)
                    frames = []
                    try:
                        self.on_audio_chunk(audio_bytes, sample_rate, channels, source)
                    except Exception as cb_exc:
                        print(f"[Audio] Callback error: {cb_exc}")
            except Exception as exc:
                print(f"[Audio] {source} read error: {exc}")
                time.sleep(0.1)

        try:
            stream.stop_stream()
            stream.close()
        except Exception:
            pass
