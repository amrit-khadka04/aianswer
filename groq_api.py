"""
Groq API integration:
  - Whisper speech-to-text transcription
  - LLM interview answer generation
"""

import io
import wave

from groq import Groq

SYSTEM_PROMPT = (
    "You are an AI interview assistant helping a candidate during a live job interview. "
    "You hear the conversation and produce a crisp, confident answer to whatever the "
    "interviewer is asking.\n\n"
    "Rules:\n"
    "1. Identify the most recent question in the transcript.\n"
    "2. Provide a 2–4 sentence, professional answer the candidate can use directly.\n"
    "3. Be specific, confident and concise.\n\n"
    "Always reply in EXACTLY this format (no extra text):\n"
    "QUESTION: <the question being asked>\n"
    "ANSWER: <your crisp 2-4 sentence answer>\n\n"
    "If no clear question is detected yet, reply:\n"
    "QUESTION: Listening…\n"
    "ANSWER: Waiting for question…"
)


class GroqAPI:
    """Handles all communication with the Groq platform."""

    def __init__(self, api_key: str,
                 llm_model: str = "llama-3.3-70b-versatile",
                 whisper_model: str = "whisper-large-v3"):
        self.api_key = api_key
        self.llm_model = llm_model
        self.whisper_model = whisper_model
        self._client = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_client(self) -> Groq:
        if not self._client:
            if not self.api_key:
                raise ValueError("Groq API key is not set. Open Settings and add your key.")
            self._client = Groq(api_key=self.api_key)
        return self._client

    def update_api_key(self, api_key: str):
        self.api_key = api_key
        self._client = None  # force re-creation with new key

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def transcribe(self, audio_bytes: bytes, sample_rate: int, channels: int = 1) -> str:
        """
        Transcribe a raw PCM (int16) audio chunk using Groq Whisper.

        Returns the transcribed string, or '' on failure/silence.
        """
        client = self._get_client()

        # Wrap raw PCM in an in-memory WAV container
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(2)          # int16 = 2 bytes per sample
            wf.setframerate(sample_rate)
            wf.writeframes(audio_bytes)
        wav_buffer.seek(0)

        try:
            result = client.audio.transcriptions.create(
                file=("audio.wav", wav_buffer, "audio/wav"),
                model=self.whisper_model,
                response_format="text",
                language="en",
            )
            return str(result).strip()
        except Exception as exc:
            print(f"[Transcription] {exc}")
            return ""

    def get_answer(self, transcript: str) -> tuple:
        """
        Ask the LLM to extract the question and provide an answer.

        Returns (question: str, answer: str).
        """
        if not transcript.strip():
            return "Listening…", "Waiting for question…"

        client = self._get_client()

        try:
            response = client.chat.completions.create(
                model=self.llm_model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Interview transcript:\n{transcript}"},
                ],
                max_tokens=350,
                temperature=0.6,
            )
            content = response.choices[0].message.content.strip()
            return _parse_response(content)
        except Exception as exc:
            print(f"[LLM] {exc}")
            return "Error", str(exc)


# ------------------------------------------------------------------
# Helper
# ------------------------------------------------------------------

def _parse_response(content: str) -> tuple:
    """Parse QUESTION: / ANSWER: from the LLM response."""
    question = "Detected question…"
    answer = content  # fallback: show raw content

    lines = content.splitlines()
    answer_lines = []
    in_answer = False

    for line in lines:
        if line.startswith("QUESTION:"):
            question = line[len("QUESTION:"):].strip()
            in_answer = False
        elif line.startswith("ANSWER:"):
            answer_lines.append(line[len("ANSWER:"):].strip())
            in_answer = True
        elif in_answer:
            answer_lines.append(line)

    if answer_lines:
        answer = "\n".join(answer_lines).strip()

    return question, answer
