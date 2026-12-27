import unittest

from conversation import Conversation


class ConversationTests(unittest.TestCase):
    def add(self, conversation, text, timestamp=10):
        conversation.speech_activity(timestamp)
        epoch = conversation.receive_audio()
        conversation.finish_audio(epoch, text)

    def test_full_long_scenario_survives_more_than_eight_chunks(self):
        conversation = Conversation()
        chunks = [f"Constraint {i}: preserve requirement {i}." for i in range(30)]
        for chunk in chunks:
            self.add(conversation, chunk)
        self.add(conversation, "How would you design this?")
        request = conversation.next_answer(3, now=14)
        self.assertEqual(request.transcript.splitlines(), chunks + ["How would you design this?"])

    def test_continuous_speech_and_short_pause_do_not_trigger_answer(self):
        conversation = Conversation()
        self.add(conversation, "Suppose the service fails.", timestamp=10)
        conversation.speech_activity(20)
        self.assertIsNone(conversation.next_answer(3, now=22))
        self.assertIsNotNone(conversation.next_answer(3, now=23))

    def test_queued_and_inflight_transcription_must_finish_first(self):
        conversation = Conversation()
        self.add(conversation, "The original requirement is zero downtime.")
        epoch = conversation.receive_audio()
        self.assertIsNone(conversation.next_answer(3, now=20))
        conversation.finish_audio(epoch, "Explain your approach.")
        self.assertIn("zero downtime", conversation.next_answer(3, now=20).transcript)

    def test_incomplete_response_retains_setup_without_repeated_requests(self):
        conversation = Conversation()
        self.add(conversation, "Imagine a production incident.")
        self.assertIsNotNone(conversation.next_answer(3, now=20))
        self.assertIsNone(conversation.next_answer(3, now=25))
        self.add(conversation, "How would you recover?")
        self.assertIn("Imagine a production incident", conversation.next_answer(3, now=30).transcript)

    def test_hold_waits_indefinitely_then_manual_answer_keeps_all_chunks(self):
        conversation = Conversation(holding=True)
        self.add(conversation, "Keep the original orders.")
        self.assertIsNone(conversation.next_answer(3, now=1000))
        epoch = conversation.begin_flush()
        self.assertIsNone(conversation.next_answer(3, now=1000))
        self.add(conversation, "How would you restore service?")
        conversation.finish_flush(epoch, True)
        request = conversation.next_answer(3, now=10)
        self.assertTrue(request.manual)
        self.assertIn("original orders", request.transcript)
        self.assertTrue(conversation.complete_answer(request, "Restore service?", "Check orders."))
        self.add(conversation, "Now explain the rollback.")
        self.assertIsNone(conversation.next_answer(3, now=1000))

    def test_failed_flush_does_not_answer_held_scenario(self):
        conversation = Conversation(holding=True)
        self.add(conversation, "How would you recover?")
        epoch = conversation.begin_flush()
        conversation.finish_flush(epoch, False)
        self.assertIsNone(conversation.next_answer(3, now=100))

    def test_empty_answer_now_does_not_auto_answer_future_held_speech(self):
        conversation = Conversation(holding=True)
        epoch = conversation.begin_flush()
        conversation.finish_flush(epoch, True)
        self.add(conversation, "Describe the design.")
        self.assertIsNone(conversation.next_answer(3, now=100))

    def test_new_speech_invalidates_answer_before_its_transcription_arrives(self):
        conversation = Conversation()
        self.add(conversation, "How would you recover?")
        request = conversation.next_answer(3, now=20)
        conversation.speech_activity(21)
        self.assertFalse(conversation.complete_answer(request, "Recover?", "Restart it."))
        self.add(conversation, "There must be no downtime.", timestamp=22)
        replacement = conversation.next_answer(3, now=30)
        self.assertIn("How would you recover", replacement.transcript)
        self.assertIn("no downtime", replacement.transcript)

    def test_enabling_hold_invalidates_answer_and_releasing_hold_retries(self):
        conversation = Conversation()
        self.add(conversation, "How would you recover?")
        request = conversation.next_answer(3, now=20)
        conversation.set_holding(True)
        self.assertFalse(conversation.complete_answer(request, "Recover?", "Restart it."))
        conversation.set_holding(False)
        self.assertIsNotNone(conversation.next_answer(3, now=30))

    def test_followup_gets_previous_scenario_separately(self):
        conversation = Conversation()
        self.add(conversation, "Suppose payments succeeded but orders failed. How would you recover?")
        request = conversation.next_answer(3, now=20)
        conversation.complete_answer(request, "Recover orders?", "Reconcile successful payments.")
        self.assertIsNone(conversation.next_answer(3, now=30))
        self.add(conversation, "What if a retry fails?")
        followup = conversation.next_answer(3, now=30)
        self.assertEqual(followup.transcript, "What if a retry fails?")
        self.assertIn("payments succeeded", followup.context)
        self.assertIn("Reconcile successful payments", followup.context)

    def test_clear_discards_inflight_transcription_and_answer(self):
        conversation = Conversation()
        self.add(conversation, "How would you recover?")
        request = conversation.next_answer(3, now=20)
        old_epoch = conversation.receive_audio()
        conversation.clear()
        self.assertFalse(conversation.finish_audio(old_epoch, "Old requirement."))
        self.assertFalse(conversation.complete_answer(request, "Recover?", "Restart it."))
        self.add(conversation, "Describe the new design.")
        new_request = conversation.next_answer(3, now=30)
        self.assertEqual(new_request.transcript, "Describe the new design.")
        self.assertEqual(new_request.context, "")

    def test_api_error_can_be_retried_manually_without_losing_text(self):
        conversation = Conversation()
        self.add(conversation, "How would you recover without losing orders?")
        request = conversation.next_answer(3, now=20)
        epoch = conversation.begin_flush()
        conversation.finish_flush(epoch, True)
        retry = conversation.next_answer(3, now=30)
        self.assertEqual(request.transcript, retry.transcript)


if __name__ == "__main__":
    unittest.main()
