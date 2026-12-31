import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from livekit.agents.llm import RealtimeModelError

from agent import (
    _instructions_for_language,
    _preferred_language,
    _request_confirmation,
    _voice_language_settings,
    is_explicit_confirmation,
    notify_realtime_failure,
)


class ConfirmationRequestTests(unittest.TestCase):
    def test_request_is_staged_and_delayed_yes_needs_a_fresh_confirmation(self):
        receptionist = SimpleNamespace(_pending=None)
        context = SimpleNamespace(session=SimpleNamespace(history=SimpleNamespace(items=[])))

        def say(text):
            context.session.history.items.append(
                SimpleNamespace(type="message", role="user", raw_text_content=text)
            )

        details = ("Asha", "9876543210", "family", "2027-01-10", "2027-01-12", 2)
        say("Please reserve a family room.")
        self.assertFalse(_request_confirmation(receptionist, context, "book", details))

        say("No, wait.")
        say("Yes, please.")
        self.assertFalse(_request_confirmation(receptionist, context, "book", details))
        say("Yes.")
        self.assertTrue(_request_confirmation(receptionist, context, "book", details))


class ConfirmationTests(unittest.TestCase):
    def test_accepts_clear_english_and_hindi_confirmation(self):
        for phrase in ("Yes, please.", "I confirm!", "हाँ", "theek hai"):
            with self.subTest(phrase=phrase):
                self.assertTrue(is_explicit_confirmation(phrase))

    def test_rejects_refusal_or_ambiguous_reply(self):
        for phrase in ("no", "yes, but wait", "sounds good", "", None):
            with self.subTest(phrase=phrase):
                self.assertFalse(is_explicit_confirmation(phrase))


class VoiceLanguageTests(unittest.TestCase):
    def test_language_preferences_configure_response_and_transcription_languages(self):
        self.assertEqual(_voice_language_settings("auto"), (None, None))
        self.assertEqual(_voice_language_settings("en"), ("en-IN", ("en-IN",)))
        self.assertEqual(_voice_language_settings("hi"), ("hi-IN", ("hi-IN",)))
        self.assertEqual(
            _voice_language_settings("hinglish"),
            ("hi-IN", ("hi-IN", "en-IN")),
        )

    def test_language_preference_reaches_the_agent_instructions(self):
        self.assertIn("speak in natural Hinglish", _instructions_for_language("hinglish"))
        self.assertIn("speak in natural Hindi", _instructions_for_language("hi"))
        self.assertIn("speak in English", _instructions_for_language("en"))

    def test_browser_language_preference_is_read_from_participant_metadata(self):
        participant = SimpleNamespace(
            identity="web-guest",
            metadata='{"preferred_language":"hinglish"}',
        )
        context = SimpleNamespace(
            room=SimpleNamespace(remote_participants={"web-guest": participant})
        )
        self.assertEqual(_preferred_language(context), "hinglish")

    def test_invalid_browser_language_metadata_falls_back_to_auto_detection(self):
        participant = SimpleNamespace(identity="web-guest", metadata="not-json")
        context = SimpleNamespace(
            room=SimpleNamespace(remote_participants={"web-guest": participant})
        )
        with self.assertLogs("hotel-agent", level="WARNING"):
            self.assertEqual(_preferred_language(context), "auto")


class VoiceFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_unrecoverable_realtime_errors_notify_the_guest(self):
        recoverable = RealtimeModelError(
            timestamp=0,
            label="test",
            error=ConnectionError("transient"),
            recoverable=True,
        )
        unrecoverable = RealtimeModelError(
            timestamp=0,
            label="test",
            error=ConnectionError("provider details"),
            recoverable=False,
        )

        with patch("agent.emit", new_callable=AsyncMock) as emit:
            await notify_realtime_failure(recoverable)
            emit.assert_not_awaited()

            await notify_realtime_failure(unrecoverable)
            emit.assert_awaited_once_with(
                "voice_session",
                False,
                "Priya's live connection was interrupted. Start a new call to continue.",
            )


if __name__ == "__main__":
    unittest.main()
