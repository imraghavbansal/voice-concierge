import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import hotel
import server
from server import app


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = hotel.DB_PATH
        self.original_legacy_path = hotel.LEGACY_PATH
        hotel.DB_PATH = Path(self.temp_dir.name) / "api.sqlite3"
        hotel.LEGACY_PATH = None
        self.client = TestClient(app, base_url="http://localhost")
        self.client.__enter__()
        self.check_in = hotel.today() + timedelta(days=10)
        self.check_out = hotel.today() + timedelta(days=12)

    def tearDown(self):
        self.client.__exit__(None, None, None)
        hotel.DB_PATH = self.original_db_path
        hotel.LEGACY_PATH = self.original_legacy_path
        self.temp_dir.cleanup()

    def booking_payload(self, **overrides):
        payload = {
            "name": "Asha Rao",
            "phone": "9876543210",
            "room": "family",
            "check_in": self.check_in.isoformat(),
            "check_out": self.check_out.isoformat(),
            "guests": 2,
            "confirmed": True,
        }
        return payload | overrides

    def test_health_and_security_headers(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["environment"], "demo")
        self.assertIn("voice_configured", response.json())
        self.assertNotIn("voice_ready", response.json())
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get("/api/health/live").json(), {"status": "alive"})
        ready = self.client.get("/api/health/ready")
        self.assertEqual(ready.status_code, 200)
        self.assertEqual(ready.json(), {"status": "ready", "database": "sqlite"})

    def test_default_realtime_model_matches_google_plugin_model_id(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(server._configuration()["voice_model"], "gemini-live-1")

    def test_availability_rejects_invalid_dates(self):
        response = self.client.get(
            "/api/availability",
            params={"check_in": "not-a-date", "check_out": self.check_out.isoformat(), "guests": 2},
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("input", response.text)

    def test_booking_requires_confirmation_and_valid_guest_data(self):
        payload = self.booking_payload(confirmed=False)
        response = self.client.post("/api/bookings", json=payload)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.get("/api/dashboard").json()["summary"]["confirmed"], 0)

        response = self.client.post(
            "/api/bookings",
            json=self.booking_payload(phone="Call 9876543210"),
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("Call 9876543210", response.text)

    def test_booking_lookup_cancellation_and_masked_dashboard(self):
        created = self.client.post("/api/bookings", json=self.booking_payload())
        self.assertEqual(created.status_code, 201)
        booking = created.json()

        dashboard = self.client.get(
            "/api/dashboard",
            params={"day": self.check_in.isoformat(), "search": booking["ref"]},
        ).json()
        self.assertEqual(dashboard["bookings"][0]["phone"], "••••••3210")

        lookup = self.client.post(
            "/api/bookings/lookup",
            json={"reference": booking["ref"], "phone": "9876543210"},
        )
        self.assertEqual(lookup.status_code, 200)
        self.assertEqual(lookup.json()["name"], "Asha Rao")

        cancelled = self.client.post(
            "/api/bookings/cancel",
            json={"reference": booking["ref"], "phone": "9876543210", "confirmed": False},
        )
        self.assertEqual(cancelled.status_code, 409)
        cancelled = self.client.post(
            "/api/bookings/cancel",
            json={"reference": booking["ref"], "phone": "9876543210", "confirmed": True},
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(
            self.client.get("/api/dashboard").json()["summary"]["cancelled"],
            1,
        )

    def test_public_demo_mode_enforces_synthetic_identity_end_to_end(self):
        identity = {
            "name": hotel.PUBLIC_DEMO_NAME,
            "phone": hotel.PUBLIC_DEMO_PHONE,
        }
        with mock.patch.dict(os.environ, {"PUBLIC_DEMO_MODE": "true"}):
            health = self.client.get("/api/health").json()
            self.assertTrue(health["public_demo_mode"])
            self.assertEqual(health["demo_booking_identity"], identity)

            created = self.client.post("/api/bookings", json=self.booking_payload(**identity))
            self.assertEqual(created.status_code, 201)
            booking = created.json()
            self.assertEqual(booking["name"], hotel.PUBLIC_DEMO_NAME)

            lookup = self.client.post(
                "/api/bookings/lookup",
                json={"reference": booking["ref"], "phone": hotel.PUBLIC_DEMO_PHONE},
            )
            self.assertEqual(lookup.status_code, 200)

            rejected_phone = self.client.post(
                "/api/bookings",
                json=self.booking_payload(name=hotel.PUBLIC_DEMO_NAME, phone="9876543210"),
            )
            self.assertEqual(rejected_phone.status_code, 422)
            self.assertIn("synthetic test number", rejected_phone.json()["error"])

            rejected_name = self.client.post(
                "/api/bookings",
                json=self.booking_payload(name="Asha Rao", phone=hotel.PUBLIC_DEMO_PHONE),
            )
            self.assertEqual(rejected_name.status_code, 422)
            self.assertIn("fictional name", rejected_name.json()["error"])

    def test_token_endpoint_does_not_expose_secrets_when_unconfigured(self):
        with mock.patch.dict(
            os.environ,
            {"LIVEKIT_URL": "", "LIVEKIT_API_KEY": "", "LIVEKIT_API_SECRET": ""},
        ):
            response = self.client.post("/api/rtc/token")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"]["missing"],
            ["LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"],
        )

    def test_token_endpoint_validates_and_passes_the_language_preference(self):
        token = mock.Mock()
        token.with_identity.return_value = token
        token.with_metadata.return_value = token
        token.with_ttl.return_value = token
        token.with_grants.return_value = token
        token.to_jwt.return_value = "signed-token"
        with (
            mock.patch.dict(
                os.environ,
                {
                    "LIVEKIT_URL": "wss://demo.livekit.cloud",
                    "LIVEKIT_API_KEY": "demo-key",
                    "LIVEKIT_API_SECRET": "demo-secret",
                },
            ),
            mock.patch("server.api.AccessToken", return_value=token),
        ):
            response = self.client.post("/api/rtc/token", json={"language": "hinglish"})
            invalid = self.client.post("/api/rtc/token", json={"language": "unsupported"})

        self.assertEqual(response.status_code, 200)
        token.with_metadata.assert_called_once_with('{"preferred_language": "hinglish"}')
        self.assertEqual(invalid.status_code, 422)

    def test_staff_dashboard_requires_a_signed_session_in_production(self):
        staff_environment = {
            "APP_ENV": "production",
            "STAFF_USERNAME": "hotel-ops",
            "STAFF_PASSWORD": "correct horse battery staple 42",
            "SESSION_SECRET": "s" * 48,
        }
        with mock.patch.dict(os.environ, staff_environment):
            self.assertEqual(self.client.get("/api/dashboard").status_code, 401)
            self.assertEqual(
                self.client.get("/api/auth/session").json(),
                {
                    "required": True,
                    "authenticated": False,
                },
            )
            bad_login = self.client.post(
                "/api/auth/login",
                json={"username": "hotel-ops", "password": "wrong"},
            )
            self.assertEqual(bad_login.status_code, 401)

            login = self.client.post(
                "/api/auth/login",
                json={
                    "username": "hotel-ops",
                    "password": "correct horse battery staple 42",
                },
            )
            self.assertEqual(login.status_code, 200)
            self.assertIn("httponly", login.headers["set-cookie"].casefold())
            self.assertIn("secure", login.headers["set-cookie"].casefold())
            cookie = login.cookies.get(server.STAFF_SESSION_COOKIE)
            self.client.cookies.clear()
            self.client.cookies.set(
                server.STAFF_SESSION_COOKIE, cookie, domain="localhost.local", path="/"
            )

            self.assertEqual(self.client.get("/api/dashboard").status_code, 200)
            self.assertEqual(
                self.client.get("/api/auth/session").json(),
                {"required": True, "authenticated": True},
            )
            self.assertEqual(self.client.post("/api/auth/logout").status_code, 200)
            self.assertEqual(self.client.get("/api/dashboard").status_code, 401)

    def test_production_rejects_missing_or_weak_staff_secrets(self):
        with mock.patch.dict(os.environ, {"APP_ENV": "production"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "STAFF_USERNAME"):
                server._validate_environment()

        with mock.patch.dict(
            os.environ,
            {
                "APP_ENV": "production",
                "STAFF_USERNAME": "hotel-ops",
                "STAFF_PASSWORD": "short",
                "SESSION_SECRET": "secret",
            },
            clear=True,
        ):
            with self.assertRaisesRegex(RuntimeError, "16 characters"):
                server._validate_environment()

    def test_malformed_staff_session_cookies_fail_closed(self):
        with mock.patch.dict(
            os.environ,
            {
                "APP_ENV": "production",
                "STAFF_USERNAME": "hotel-ops",
                "STAFF_PASSWORD": "correct horse battery staple 42",
                "SESSION_SECRET": "s" * 48,
            },
        ):
            self.assertIsNone(server._session_username("not.a.valid.cookie"))
            self.assertIsNone(server._session_username("☃.invalid"))


if __name__ == "__main__":
    unittest.main()
