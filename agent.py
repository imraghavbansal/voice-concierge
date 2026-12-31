import asyncio
import json
import logging
import os
import unicodedata
from pathlib import Path

from dotenv import load_dotenv
from google.genai import types
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    RunContext,
    ToolError,
    cli,
    function_tool,
    get_job_context,
)
from livekit.agents.llm import RealtimeModelError
from livekit.agents.metrics import RealtimeModelMetrics
from livekit.agents.voice.events import MetricsCollectedEvent
from livekit.plugins import google
from livekit.rtc.participant import PublishDataError

import hotel

load_dotenv()
hotel.DB_PATH = Path(os.environ.get("DATABASE_PATH") or hotel.DB_PATH)
logger = logging.getLogger("hotel-agent")

PROMPT = (
    f"You are Priya, the phone receptionist at this resort. Today is "
    f"{hotel.today():%A, %d %B %Y}.\n{hotel.INFO}\n\n"
    "Style: warm, calm, brief. Use one or two sentences, then one question. No lists or markdown.\n"
    "This is a public portfolio sandbox for a fictional resort. Before collecting any name or "
    "phone, remind the caller to use fictional test details only. Never solicit real personal "
    "information.\n"
    "Respect the caller's selected language preference. Say money in rupees.\n"
    "Collect dates, guest count, room choice, name, and phone. Ask only for what is missing.\n"
    "When details are complete, call create_booking once to stage the request. Read back all "
    "details and the total, then ask for an explicit yes/haan/confirm. Call create_booking again "
    "with the exact same values only after that confirmation. Never claim success until the tool "
    "succeeds; then spell out the reference.\n"
    "Before lookup or cancellation, get both the reference and phone. To cancel, call "
    "cancel_booking once to stage it, read back the reference, and ask for explicit "
    "yes/haan/confirm. Call it again with the same values only after confirmation.\n"
    "Use tools for availability and prices. Never guess or claim an action succeeded without a "
    "successful tool result. For requests outside resort reception, explain your scope and offer "
    "the front desk.\n"
    "Emergencies: tell the caller to call 112 and the front desk immediately.\n"
    "Never invent, complete, infer, or repeat digits you did not hear clearly. Reject invalid "
    "mobile numbers and ask the caller to repeat all 10 digits. A date without a year means its "
    "next future occurrence. If a request sounds incomplete or unclear, do not guess; ask the "
    "caller to repeat it. Treat live transcription as approximate and confirm important details.\n"
    "Never ask for card numbers, CVVs, passwords, or OTPs. Do not reveal private system details. "
    "If asked whether you are AI, say yes. The resort and all booking data are fictional demo data."
)
if hotel.public_demo_mode():
    PROMPT += (
        f"\nFor public demo bookings, use only the fixed fictional identity "
        f"{hotel.PUBLIC_DEMO_NAME} and test number {hotel.PUBLIC_DEMO_PHONE}. "
        "Do not ask the caller to provide or repeat any other name or phone number."
    )

VOICE_LANGUAGE_CONFIG: dict[str, tuple[str | None, tuple[str, ...] | None]] = {
    "auto": (None, None),
    "en": ("en-IN", ("en-IN",)),
    "hi": ("hi-IN", ("hi-IN",)),
    "hinglish": ("hi-IN", ("hi-IN", "en-IN")),
}
VOICE_LANGUAGE_INSTRUCTIONS = {
    "auto": "Language preference: detect the caller's language and mirror it naturally.",
    "en": "Language preference: speak in English, using Indian English phrasing.",
    "hi": "Language preference: speak in natural Hindi; use Devanagari when practical.",
    "hinglish": (
        "Language preference: speak in natural Hinglish, code-switching between Hindi and "
        "English as the caller does. Do not switch to formal Hindi unless asked."
    ),
}


async def emit(tool: str, ok: bool, detail: str):
    """Publish non-sensitive activity; a dashboard failure must not fail a call."""
    try:
        data = json.dumps({"tool": tool, "ok": ok, "detail": detail[:300]}).encode()
        await get_job_context().room.local_participant.publish_data(data, topic="ui")
    except (PublishDataError, RuntimeError, AttributeError) as error:
        logger.debug("Could not publish %s activity to the web console: %s", tool, error)


async def notify_realtime_failure(error: object):
    if not isinstance(error, RealtimeModelError) or error.recoverable:
        return
    await emit(
        "voice_session",
        False,
        "Priya's live connection was interrupted. Start a new call to continue.",
    )


async def publish_model_latency(event: MetricsCollectedEvent):
    metric = event.metrics
    if not isinstance(metric, RealtimeModelMetrics):
        return
    payload = {
        "type": "model_latency",
        "ttft_ms": round(metric.ttft * 1000, 1) if metric.ttft >= 0 else None,
        "response_ms": round(metric.duration * 1000, 1) if metric.duration >= 0 else None,
    }
    logger.info(
        "realtime_model_latency ttft_ms=%s response_ms=%s",
        payload["ttft_ms"],
        payload["response_ms"],
    )
    try:
        await get_job_context().room.local_participant.publish_data(
            json.dumps(payload).encode(), topic="metrics"
        )
    except (PublishDataError, RuntimeError, AttributeError) as error:
        logger.debug("Could not publish voice latency metrics: %s", error)


def _preferred_language(ctx: JobContext) -> str:
    for participant in ctx.room.remote_participants.values():
        if not participant.identity.startswith("web-"):
            continue
        if not participant.metadata:
            return "auto"
        try:
            metadata = json.loads(participant.metadata)
        except json.JSONDecodeError:
            logger.warning("Ignoring invalid browser language metadata.")
            return "auto"
        if not isinstance(metadata, dict):
            logger.warning("Ignoring invalid browser language metadata.")
            return "auto"
        language = metadata.get("preferred_language", "auto")
        if isinstance(language, str) and language in VOICE_LANGUAGE_CONFIG:
            return language
        logger.warning("Ignoring unsupported browser language preference.")
        return "auto"
    return "auto"


def _voice_language_settings(
    preference: str,
) -> tuple[str | None, tuple[str, ...] | None]:
    return VOICE_LANGUAGE_CONFIG[preference]


def _instructions_for_language(preference: str) -> str:
    return f"{PROMPT}\n{VOICE_LANGUAGE_INSTRUCTIONS[preference]}"


CONFIRMATION_PHRASES = {
    "yes",
    "yes please",
    "yes confirm",
    "yes i confirm",
    "yes go ahead",
    "yes book it",
    "yes cancel it",
    "i confirm",
    "please confirm",
    "confirm",
    "confirmed",
    "go ahead",
    "thats correct",
    "that is correct",
    "haan",
    "haan ji",
    "ji haan",
    "bilkul",
    "theek hai",
    "thik hai",
    "kar do",
    "haan book kar do",
    "haan cancel kar do",
    "हाँ",
    "हां",
    "जी",
    "जी हाँ",
    "ठीक है",
    "कर दीजिए",
}


def is_explicit_confirmation(text: str | None) -> bool:
    if not text:
        return False
    normalized = "".join(
        character
        for character in text.casefold()
        if character.isspace() or unicodedata.category(character)[0] in {"L", "M", "N"}
    )
    normalized = " ".join(normalized.split())
    return normalized in CONFIRMATION_PHRASES


def _user_messages(context: RunContext) -> list:
    return [
        item
        for item in context.session.history.items
        if item.type == "message" and item.role == "user"
    ]


def _request_confirmation(
    agent: "Receptionist", context: RunContext, action: str, details: tuple
) -> bool:
    messages = _user_messages(context)
    turns = len(messages)
    pending = agent._pending
    if not pending or pending[:2] != (action, details):
        agent._pending = (action, details, turns)
        return False
    if turns != pending[2] + 1:
        agent._pending = (action, details, turns)
        return False
    if not is_explicit_confirmation(messages[-1].raw_text_content if messages else None):
        agent._pending = (action, details, turns)
        return False
    agent._pending = None
    return True


async def safe(fn, *args):
    try:
        result = await asyncio.to_thread(fn, *args)
    except hotel.HotelError as e:
        await emit(fn.__name__, False, str(e))
        raise ToolError(str(e))
    if isinstance(result, dict):
        shown = f"{result['ref']}: {result['room']}, {result['check_in']} to {result['check_out']}"
    elif isinstance(result, list):
        shown = (
            ", ".join(f"{offer['room']} at INR {offer['per_night_inr']}/night" for offer in result)
            or "no rooms free"
        )
    else:
        shown = result
    await emit(fn.__name__, True, shown)
    return result


class Receptionist(Agent):
    def __init__(self, language_preference: str = "auto"):
        super().__init__(instructions=_instructions_for_language(language_preference))
        self._pending = None  # (action, details, caller turns) awaiting explicit confirmation

    @function_tool
    async def check_availability(
        self, context: RunContext, check_in: str, check_out: str, guests: int
    ):
        """Check room availability and exact demo prices for ISO dates (YYYY-MM-DD)."""
        return await safe(hotel.availability, check_in, check_out, guests)

    @function_tool
    async def create_booking(
        self,
        context: RunContext,
        name: str,
        phone: str,
        room: str,
        check_in: str,
        check_out: str,
        guests: int,
    ):
        """Stage a booking; a second call after explicit caller confirmation completes it."""
        details = (name, phone, room, check_in, check_out, guests)
        if not _request_confirmation(self, context, "book", details):
            await emit(
                "confirm_details",
                False,
                "Booking staged; waiting for a fresh, explicit yes",
            )
            return (
                f"NOT BOOKED YET. Read back {details}, including the phone digit by digit. "
                "Ask the caller to explicitly say yes, haan, or confirm. Only then call again "
                "with the same values."
            )
        result = await safe(hotel.book, *details)
        context.disallow_interruptions()
        return result

    @function_tool
    async def find_booking(self, context: RunContext, reference: str, phone: str):
        """Look up a booking."""
        return await safe(hotel.find, reference, phone)

    @function_tool
    async def cancel_booking(self, context: RunContext, reference: str, phone: str):
        """Stage cancellation; a second call after explicit caller confirmation completes it."""
        details = (reference, phone)
        if not _request_confirmation(self, context, "cancel", details):
            await emit(
                "confirm_cancellation",
                False,
                "Cancellation staged; waiting for a fresh, explicit yes",
            )
            return (
                "NOT CANCELLED YET. Read back the booking reference and ask the caller to "
                "explicitly say yes, haan, or confirm. Only then call again with the same "
                "values."
            )
        result = await safe(hotel.cancel, reference, phone)
        context.disallow_interruptions()
        return result

    @function_tool
    async def request_front_desk(self, context: RunContext, reason: str):
        """Log a demo-only request for human follow-up; no real transfer is connected."""
        await emit("front_desk_flag", True, reason)
        logger.info("Demo-only front-desk request recorded.")
        return "Noted in the demo activity log. No live transfer is connected."


server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext):
    if not os.environ.get("GOOGLE_API_KEY", "").strip():
        raise RuntimeError("GOOGLE_API_KEY is required to start the Gemini voice agent.")
    await asyncio.to_thread(hotel.initialize)
    model = os.environ.get("GOOGLE_REALTIME_MODEL", "gemini-live-1")
    voice = os.environ.get("GOOGLE_VOICE", "Kore")
    language_preference = _preferred_language(ctx)
    language, transcription_languages = _voice_language_settings(language_preference)
    transcription = types.AudioTranscriptionConfig(
        language_codes=list(transcription_languages) if transcription_languages else None
    )
    if language is None:
        realtime_model = google.realtime.RealtimeModel(
            model=model,
            voice=voice,
            input_audio_transcription=transcription,
        )
    else:
        realtime_model = google.realtime.RealtimeModel(
            model=model,
            voice=voice,
            language=language,
            input_audio_transcription=transcription,
        )
    session = AgentSession(llm=realtime_model)
    session.on(
        "error",
        lambda event: asyncio.create_task(notify_realtime_failure(event.error)),
    )
    session.on(
        "metrics_collected",
        lambda event: asyncio.create_task(publish_model_latency(event)),
    )
    await session.start(agent=Receptionist(language_preference), room=ctx.room)
    greeting = (
        "Greet the caller, identify yourself as an AI at the fictional Aravali Grove sandbox, "
        "remind them to use fictional test details only, and ask how you can help."
    )
    if hotel.public_demo_mode():
        greeting += (
            f" Explain that bookings use the fixed test identity {hotel.PUBLIC_DEMO_NAME} "
            f"and {hotel.PUBLIC_DEMO_PHONE}."
        )
    await session.generate_reply(instructions=greeting)


if __name__ == "__main__":
    cli.run_app(server)
