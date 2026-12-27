"""Offline coverage for scenario prompts, API failures, and demo responses."""

import io
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock

from groq_api import (
    GroqAPI,
    SYSTEM_PROMPT,
    TestGroqAPI,
    WAITING_RESPONSE,
    _parse_response,
    is_substantive_answer,
)


SCENARIO_CHUNKS = [
    "Imagine our checkout service slows down after a release. Orders must not be lost.",
    "The database CPU is high and retries are increasing.",
    "We cannot take the service offline, and some payments already succeeded.",
    "How would you diagnose the problem and safely restore service without losing any orders?",
]


class GroqAnswerTests(unittest.TestCase):
    def setUp(self):
        self.api = GroqAPI("test-key")
        self.client = MagicMock()
        self.api._client = self.client

    def respond_with(self, content):
        self.client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )

    def test_prompt_keeps_full_pending_scenario_separate_from_answered_context(self):
        context = "QUESTION: How do you work with a team?\nANSWER: I communicate clearly."
        pending = "\n".join(SCENARIO_CHUNKS)
        self.respond_with("QUESTION: How would you recover checkout?\nANSWER: I would inspect retries.")

        question, answer = self.api.get_answer(pending, context)

        self.assertEqual(question, "How would you recover checkout?")
        self.assertTrue(is_substantive_answer(question, answer))
        args = self.client.chat.completions.create.call_args.kwargs
        self.assertEqual(args["messages"][0], {"role": "system", "content": SYSTEM_PROMPT})
        message = args["messages"][1]["content"]
        self.assertIn(f"<conversation_context>\n{context}\n</conversation_context>", message)
        self.assertIn(f"<pending_transcript>\n{pending}\n</pending_transcript>", message)
        self.assertGreaterEqual(args["max_tokens"], 700)

    def test_large_pending_transcript_is_not_truncated_by_api(self):
        pending = SCENARIO_CHUNKS[0] + "\n" + ("Additional scenario constraint. " * 700)
        pending += "\n" + SCENARIO_CHUNKS[-1]
        self.respond_with("QUESTION: How would you respond?\nANSWER: I would check the constraints.")
        self.api.get_answer(pending)
        message = self.client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertIn(pending, message)

    def test_setup_waiting_response_is_canonical(self):
        self.respond_with("QUESTION: Listening…\nANSWER: Waiting for question...")
        self.assertEqual(self.api.get_answer(SCENARIO_CHUNKS[0]), WAITING_RESPONSE)

    def test_empty_pending_never_reanswers_context(self):
        self.assertEqual(self.api.get_answer(" \n", "What is Python?"), WAITING_RESPONSE)
        self.client.chat.completions.create.assert_not_called()

    def test_api_error_propagates_for_controller_retry(self):
        self.client.chat.completions.create.side_effect = RuntimeError("Try again")
        with self.assertRaisesRegex(RuntimeError, "Try again"):
            self.api.get_answer("How would you restore service?")

    def test_malformed_response_propagates_for_controller_retry(self):
        self.respond_with("The service is temporarily unavailable.")
        with self.assertRaises(ValueError):
            self.api.get_answer("How would you restore service?")

    def test_transcription_error_propagates_instead_of_becoming_silence(self):
        self.client.audio.transcriptions.create.side_effect = RuntimeError("Try audio again")
        with self.assertRaisesRegex(RuntimeError, "Try audio again"):
            self.api.transcribe(b"\x00\x00\x01\x00", 16000)

    def test_transcription_wraps_audio_and_returns_trimmed_text(self):
        def transcribe(**kwargs):
            name, buffer, mime_type = kwargs["file"]
            self.assertEqual((name, mime_type), ("audio.wav", "audio/wav"))
            with wave.open(io.BytesIO(buffer.getvalue()), "rb") as wav:
                self.assertEqual(wav.getframerate(), 16000)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.readframes(2), b"\x00\x00\x01\x00")
            return "  Scenario setup.  "

        self.client.audio.transcriptions.create.side_effect = transcribe
        self.assertEqual(self.api.transcribe(b"\x00\x00\x01\x00", 16000), "Scenario setup.")


class AnswerParsingTests(unittest.TestCase):
    def test_complete_multiline_answer_is_preserved(self):
        content = (
            "QUESTION: How would you restore service without losing orders?\n"
            "ANSWER: 1. Inspect retries.\n2. Verify payment state before retrying."
        )
        question, answer = _parse_response(content)
        self.assertTrue(is_substantive_answer(question, answer))
        self.assertEqual(answer, "1. Inspect retries.\n2. Verify payment state before retrying.")

    def test_case_whitespace_and_multiline_question_are_accepted(self):
        question, answer = _parse_response(
            "  question: We cannot stop checkout.\nHow would you recover?\n"
            "  answer: I would apply a reversible mitigation.\n"
        )
        self.assertEqual(question, "We cannot stop checkout.\nHow would you recover?")
        self.assertEqual(answer, "I would apply a reversible mitigation.")

    def test_waiting_punctuation_and_case_are_normalised(self):
        for question, answer in [
            ("Listening.", "Waiting for question."),
            ("Listening...", "Waiting for question..."),
            (" Listening… ", " Waiting for question… "),
            ("LISTENING", "WAITING FOR A QUESTION"),
            ("No complete question yet.", "Waiting for a complete question."),
        ]:
            with self.subTest(question=question, answer=answer):
                self.assertFalse(is_substantive_answer(question, answer))
                self.assertEqual(_parse_response(f"QUESTION: {question}\nANSWER: {answer}"),
                                 WAITING_RESPONSE)

    def test_invalid_pairs_cannot_consume_pending_context(self):
        for question, answer in [
            (None, "An answer."),
            ("A question?", None),
            ("", "An answer."),
            ("A question?", "  "),
            ("...", "An answer."),
            ("Error", "Rate limited"),
            ("Error: unavailable", "Please retry"),
            ("A question?", "Error: unavailable"),
            ("Detected question…", "unstructured output"),
            ("QUESTION: A question?", "ANSWER: An answer."),
        ]:
            with self.subTest(question=question, answer=answer):
                self.assertFalse(is_substantive_answer(question, answer))

    def test_malformed_model_output_raises(self):
        for content in [
            None, "", "Unstructured answer", "ANSWER: No question label.",
            "QUESTION: No answer label?", "QUESTION: \nANSWER: An answer.",
            "QUESTION: A question?\nANSWER: ",
            "QUESTION: ...\nANSWER: ...",
            "QUESTION: Error\nANSWER: Rate limited",
            "QUESTION: A question?\nANSWER: Error: unavailable",
            "QUESTION: First?\nQUESTION: Second?\nANSWER: An answer.",
            "QUESTION: First?\nANSWER: First.\nANSWER: Second.",
        ]:
            with self.subTest(content=content):
                with self.assertRaises(ValueError):
                    _parse_response(content)

    def test_real_answers_with_listening_or_error_terms_are_not_placeholders(self):
        self.assertTrue(is_substantive_answer(
            "How do listening skills help?", "Listening carefully helps me clarify the constraints."
        ))
        self.assertTrue(is_substantive_answer(
            "How do you approach error handling?", "Error handling should preserve useful context."
        ))


class DemoAnswerTests(unittest.TestCase):
    def setUp(self):
        self.api = TestGroqAPI()

    def test_setup_chunks_wait_then_complete_scenario_gets_an_answer(self):
        for count in range(1, len(SCENARIO_CHUNKS)):
            with self.subTest(chunks=count):
                self.assertEqual(self.api.get_answer("\n".join(SCENARIO_CHUNKS[:count])),
                                 WAITING_RESPONSE)
        question, answer = self.api.get_answer("\n".join(SCENARIO_CHUNKS))
        self.assertEqual(question, SCENARIO_CHUNKS[-1])
        self.assertTrue(is_substantive_answer(question, answer))
        self.assertIn("idempotency", answer)
        self.assertIn("keeping checkout available", answer)
        self.assertIn("reconcile affected orders", answer)

    def test_old_questions_in_context_do_not_trigger_demo_answer(self):
        self.assertEqual(self.api.get_answer(SCENARIO_CHUNKS[0], "How do you use Python?"),
                         WAITING_RESPONSE)
        self.assertEqual(self.api.get_answer("", "How do you use Python?"), WAITING_RESPONSE)

    def test_latest_complete_question_wins_over_earlier_keyword(self):
        question, _ = self.api.get_answer(
            "How have you used Python in a project? How do you handle working with a team?"
        )
        self.assertEqual(question, TestGroqAPI._ANSWERS["team"][0])

    def test_latest_unpunctuated_request_wins(self):
        question, _ = self.api.get_answer(
            "How have you used Python in a project?\nTell me about a difficult problem you solved"
        )
        self.assertEqual(question, TestGroqAPI._ANSWERS["problem"][0])

    def test_keyword_in_setup_does_not_trigger_answer(self):
        self.assertEqual(self.api.get_answer("Our team works on a Python service."), WAITING_RESPONSE)
        self.assertEqual(self.api.get_answer("Suppose a production service is slow."), WAITING_RESPONSE)

    def test_complete_imperative_does_not_require_a_question_mark(self):
        for request in (
            "Design a system for collecting logs",
            "Troubleshoot the service using the information above",
            "Imagine a slow service and explain how you would diagnose it",
        ):
            with self.subTest(request=request):
                self.assertTrue(is_substantive_answer(*self.api.get_answer(request)))

    def test_followup_uses_scenario_context(self):
        question, answer = self.api.get_answer(
            "How would you validate that?", "\n".join(SCENARIO_CHUNKS)
        )
        self.assertEqual(question, "How would you validate that?")
        self.assertIn("completed payments", answer)

    def test_unrelated_question_after_scenario_uses_its_own_answer(self):
        result = self.api.get_answer(
            "Tell me about a difficult problem you solved.", "\n".join(SCENARIO_CHUNKS)
        )
        self.assertEqual(result, TestGroqAPI._ANSWERS["problem"])


if __name__ == "__main__":
    unittest.main()
