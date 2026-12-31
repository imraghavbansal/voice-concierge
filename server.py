"""Same-origin API and web application for the Aravali Grove portfolio demo."""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from livekit import api
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, field_validator
from starlette.staticfiles import StaticFiles

import hotel

load_dotenv()
hotel.DB_PATH = Path(os.environ.get("DATABASE_PATH") or hotel.DB_PATH)
PAGE = Path(__file__).parent / "web" / "index.html"
ROOM_TYPE = Literal["deluxe", "family", "villa"]
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    if host.strip()
]
if os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(os.environ["RENDER_EXTERNAL_HOSTNAME"])
STAFF_SESSION_COOKIE = "hotel_staff_session"
STAFF_SESSION_TTL_SECONDS = 8 * 60 * 60
EPHEMERAL_SESSION_KEY = secrets.token_bytes(32)
logger = logging.getLogger("hotel-api")


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class BookingRequest(StrictRequest):
    name: StrictStr = Field(min_length=1, max_length=100)
    phone: StrictStr = Field(min_length=10, max_length=20)
    room: ROOM_TYPE
    check_in: date
    check_out: date
    guests: StrictInt = Field(ge=1, le=6)
    confirmed: StrictBool

    @field_validator("check_in", "check_out", mode="before")
    @classmethod
    def require_iso_date(cls, value):
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("Use an ISO date in YYYY-MM-DD format.")
        return value


class LookupRequest(StrictRequest):
    reference: StrictStr = Field(min_length=8, max_length=10)
    phone: StrictStr = Field(min_length=10, max_length=20)


class CancellationRequest(LookupRequest):
    confirmed: StrictBool


class VoiceTokenRequest(StrictRequest):
    language: Literal["auto", "en", "hi", "hinglish"] = "auto"


class StaffLoginRequest(StrictRequest):
    username: StrictStr = Field(min_length=1, max_length=100)
    password: StrictStr = Field(min_length=1, max_length=256)


def _configured(key: str) -> bool:
    value = os.environ.get(key, "").strip().casefold()
    return bool(value and not value.startswith(("paste_", "your_")) and "your-project" not in value)


def _staff_auth_enabled() -> bool:
    return os.environ.get("APP_ENV", "demo").casefold() == "production" or bool(
        os.environ.get("STAFF_USERNAME", "").strip() and os.environ.get("STAFF_PASSWORD", "")
    )


def _validate_environment() -> None:
    environment = os.environ.get("APP_ENV", "demo").casefold()
    username = os.environ.get("STAFF_USERNAME", "").strip()
    password = os.environ.get("STAFF_PASSWORD", "")
    secret = os.environ.get("SESSION_SECRET", "")
    if environment not in {"demo", "development", "staging", "production"}:
        raise RuntimeError("APP_ENV must be demo, development, staging, or production.")
    if bool(username) != bool(password):
        raise RuntimeError("Set both STAFF_USERNAME and STAFF_PASSWORD, or neither.")
    if environment in {"staging", "production"}:
        if not username or len(password) < 16 or not password.strip():
            raise RuntimeError(
                f"{environment.title()} requires STAFF_USERNAME and a non-blank "
                "STAFF_PASSWORD of at least 16 characters."
            )
        if len(secret.encode("utf-8")) < 32:
            raise RuntimeError(
                f"{environment.title()} requires a SESSION_SECRET of at least 32 bytes."
            )


def _session_signing_key() -> bytes:
    secret = os.environ.get("SESSION_SECRET", "")
    return secret.encode("utf-8") if secret else EPHEMERAL_SESSION_KEY


def _encode_session(username: str) -> str:
    payload = json.dumps(
        {"sub": username, "exp": int(time.time()) + STAFF_SESSION_TTL_SECONDS},
        separators=(",", ":"),
    ).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    signature = hmac.new(_session_signing_key(), encoded.encode("ascii"), hashlib.sha256)
    return f"{encoded}.{base64.urlsafe_b64encode(signature.digest()).rstrip(b'=').decode('ascii')}"


def _session_username(cookie: str | None) -> str | None:
    if not cookie or "." not in cookie:
        return None
    encoded, supplied_signature = cookie.rsplit(".", 1)
    try:
        expected_signature = hmac.new(
            _session_signing_key(), encoded.encode("ascii"), hashlib.sha256
        ).digest()
        signature = base64.urlsafe_b64decode(
            supplied_signature + "=" * (-len(supplied_signature) % 4)
        )
        payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        claims = json.loads(payload)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not hmac.compare_digest(signature, expected_signature) or not isinstance(claims, dict):
        return None
    username = claims.get("sub")
    expires_at = claims.get("exp")
    expected_username = os.environ.get("STAFF_USERNAME", "").strip()
    if (
        not isinstance(username, str)
        or not hmac.compare_digest(username, expected_username)
        or type(expires_at) is not int
        or expires_at <= int(time.time())
    ):
        return None
    return username


def require_staff(request: Request) -> str | None:
    if not _staff_auth_enabled():
        return None
    username = _session_username(request.cookies.get(STAFF_SESSION_COOKIE))
    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Staff sign-in required."
        )
    return username


def _configuration() -> dict:
    livekit_url = os.environ.get("LIVEKIT_URL", "").strip()
    url_scheme = urlparse(livekit_url).scheme
    return {
        "livekit": all(
            _configured(key) for key in ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
        )
        and url_scheme in {"ws", "wss"},
        "google": _configured("GOOGLE_API_KEY"),
        "voice_model": os.environ.get("GOOGLE_REALTIME_MODEL", "gemini-live-1"),
        "database": hotel.database_kind(),
        "staff_auth": _staff_auth_enabled(),
    }


def _secure_cookie() -> bool:
    return os.environ.get("APP_ENV", "demo").casefold() in {"staging", "production"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    _validate_environment()
    hotel.initialize()
    yield


app = FastAPI(
    title="Aravali Grove Voice Concierge",
    description=(
        "A portfolio-grade sandbox for a fictional resort receptionist. "
        "All inventory and reservation records are demo data."
    ),
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
app.mount("/assets", StaticFiles(directory=PAGE.parent), name="assets")


@app.middleware("http")
async def response_security_headers(request: Request, call_next):
    started_at = time.perf_counter()
    request_id = uuid.uuid4().hex[:16]
    response = await call_next(request)
    duration_ms = (time.perf_counter() - started_at) * 1000
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self)"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline'; "
        "connect-src 'self' https: wss:; "
        "media-src 'self' blob:; "
        "img-src 'self' data:; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    logger.info(
        "http_request request_id=%s method=%s path=%s status=%d duration_ms=%.2f",
        request_id,
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    return response


@app.exception_handler(hotel.HotelError)
async def hotel_error_handler(_: Request, error: hotel.HotelError):
    if isinstance(error, hotel.NotFoundError):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(error, hotel.ConflictError):
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_422_UNPROCESSABLE_CONTENT
    return JSONResponse(status_code=code, content={"error": str(error)})


@app.exception_handler(RequestValidationError)
async def request_validation_handler(_: Request, error: RequestValidationError):
    safe_errors = [
        {"field": ".".join(str(part) for part in item["loc"]), "message": item["msg"]}
        for item in error.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"error": "The request contains invalid fields.", "fields": safe_errors},
    )


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(PAGE, media_type="text/html")


@app.get("/api/health", tags=["system"])
def health() -> dict:
    config = _configuration()
    return {
        "status": "ok",
        "environment": os.environ.get("APP_ENV", "demo").casefold(),
        "property": "Aravali Grove Resort",
        "configuration": config,
        "voice_configured": config["livekit"] and config["google"],
        "public_demo_mode": hotel.public_demo_mode(),
        "demo_booking_identity": (
            {"name": hotel.PUBLIC_DEMO_NAME, "phone": hotel.PUBLIC_DEMO_PHONE}
            if hotel.public_demo_mode()
            else None
        ),
    }


@app.get("/api/health/live", tags=["system"])
def liveness() -> dict:
    return {"status": "alive"}


@app.get("/api/health/ready", tags=["system"])
def readiness() -> dict:
    hotel.check_database()
    return {"status": "ready", "database": hotel.database_kind()}


@app.get("/api/auth/session", tags=["auth"])
def staff_session(request: Request) -> dict:
    required = _staff_auth_enabled()
    username = _session_username(request.cookies.get(STAFF_SESSION_COOKIE)) if required else None
    return {
        "required": required,
        "authenticated": not required or username is not None,
    }


@app.post("/api/auth/login", tags=["auth"])
def staff_login(payload: StaffLoginRequest, response: Response) -> dict:
    username = os.environ.get("STAFF_USERNAME", "").strip()
    password = os.environ.get("STAFF_PASSWORD", "")
    if not _staff_auth_enabled() or not username or not password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Staff authentication is not configured.",
        )
    username_matches = hmac.compare_digest(payload.username, username)
    password_matches = hmac.compare_digest(payload.password, password)
    if not (username_matches and password_matches):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials.")
    response.set_cookie(
        STAFF_SESSION_COOKIE,
        _encode_session(username),
        max_age=STAFF_SESSION_TTL_SECONDS,
        httponly=True,
        secure=_secure_cookie(),
        samesite="strict",
        path="/",
    )
    return {"authenticated": True}


@app.post("/api/auth/logout", tags=["auth"])
def staff_logout(response: Response) -> dict:
    response.delete_cookie(
        STAFF_SESSION_COOKIE,
        httponly=True,
        secure=_secure_cookie(),
        samesite="strict",
        path="/",
    )
    return {"authenticated": False}


@app.get("/api/dashboard", tags=["dashboard"])
def dashboard(
    day: date | None = None,
    search: str = Query(default="", max_length=100),
    limit: int = Query(default=100, ge=1, le=250),
    _: str | None = Depends(require_staff),
) -> dict:
    return hotel.dashboard_state(day or hotel.today(), search, limit)


@app.get("/api/availability", tags=["reservations"])
def availability(
    check_in: date,
    check_out: date,
    guests: int = Query(ge=1, le=6),
) -> dict:
    return {
        "offers": hotel.availability(check_in, check_out, guests),
        "check_in": check_in.isoformat(),
        "check_out": check_out.isoformat(),
        "guests": guests,
    }


@app.post("/api/bookings", status_code=status.HTTP_201_CREATED, tags=["reservations"])
def create_booking(payload: BookingRequest) -> dict:
    if not payload.confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A separate explicit confirmation is required before creating a booking.",
        )
    return hotel.book(
        payload.name,
        payload.phone,
        payload.room,
        payload.check_in,
        payload.check_out,
        payload.guests,
        source="web",
    )


@app.post("/api/bookings/lookup", tags=["reservations"])
def lookup_booking(payload: LookupRequest) -> dict:
    return hotel.find(payload.reference, payload.phone)


@app.post("/api/bookings/cancel", tags=["reservations"])
def cancel_booking(payload: CancellationRequest) -> dict:
    if not payload.confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A separate explicit confirmation is required before cancelling a booking.",
        )
    return {"message": hotel.cancel(payload.reference, payload.phone, source="web")}


@app.post("/api/rtc/token", tags=["voice"])
def rtc_token(payload: VoiceTokenRequest | None = None) -> dict:
    required = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET")
    missing = [key for key in required if not _configured(key)]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"message": "Browser voice is not configured.", "missing": missing},
        )
    config = _configuration()
    if not config["livekit"]:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LIVEKIT_URL must use ws:// or wss://.",
        )

    room_name = f"guest-{uuid.uuid4().hex[:12]}"
    identity = f"web-{uuid.uuid4().hex[:12]}"
    preferred_language = payload.language if payload is not None else "auto"
    try:
        token = (
            api.AccessToken()
            .with_identity(identity)
            .with_metadata(json.dumps({"preferred_language": preferred_language}))
            .with_ttl(timedelta(minutes=15))
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=room_name,
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_data=True,
                )
            )
            .to_jwt()
        )
    except (ValueError, RuntimeError) as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not issue a LiveKit access token. Check the project credentials.",
        ) from error
    return {"url": os.environ["LIVEKIT_URL"], "token": token, "room": room_name}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        access_log=False,
    )
