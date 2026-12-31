import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest import mock

import hotel
from hotel import ConflictError


@unittest.skipUnless(
    os.environ.get("POSTGRES_TEST_URL"),
    "Set POSTGRES_TEST_URL to a disposable PostgreSQL database to run integration tests.",
)
class PostgresIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.original_db_path = hotel.DB_PATH
        cls.original_legacy_path = hotel.LEGACY_PATH
        hotel.DB_PATH = Path(cls.temp_dir.name) / "unused.sqlite3"
        hotel.LEGACY_PATH = None
        cls.database_environment = mock.patch.dict(
            os.environ, {"DATABASE_URL": os.environ["POSTGRES_TEST_URL"]}
        )
        cls.database_environment.start()
        hotel.initialize()

    @classmethod
    def tearDownClass(cls):
        cls.database_environment.stop()
        hotel.DB_PATH = cls.original_db_path
        hotel.LEGACY_PATH = cls.original_legacy_path
        cls.temp_dir.cleanup()

    def test_postgres_booking_lookup_and_cancellation_round_trip(self):
        check_in = hotel.today() + timedelta(days=120)
        check_out = check_in + timedelta(days=2)
        booking = hotel.book(
            "Postgres Test Guest",
            "9876543210",
            "family",
            check_in,
            check_out,
            2,
            source="web",
        )

        self.assertEqual(hotel.find(booking["ref"], "9876543210")["status"], "confirmed")
        self.assertIn(
            booking["ref"],
            hotel.cancel(booking["ref"], "9876543210", source="web"),
        )
        self.assertEqual(hotel.find(booking["ref"], "9876543210")["status"], "cancelled")

    def test_postgres_advisory_lock_prevents_inventory_oversell(self):
        check_in = hotel.today() + timedelta(days=180)
        check_out = check_in + timedelta(days=1)

        guest_names = (
            "Asha",
            "Bela",
            "Chet",
            "Diya",
            "Esha",
            "Fara",
            "Gautam",
            "Hema",
            "Ira",
            "Jai",
            "Kavi",
        )

        def try_booking(name):
            try:
                return hotel.book(
                    f"{name} Guest",
                    "9876543210",
                    "deluxe",
                    check_in,
                    check_out,
                    2,
                    source="web",
                )
            except ConflictError:
                return None

        with ThreadPoolExecutor(max_workers=11) as executor:
            results = list(executor.map(try_booking, guest_names))

        accepted = [booking for booking in results if booking]
        self.assertEqual(len(accepted), hotel.ROOMS["deluxe"][0])
        for booking in accepted:
            hotel.cancel(booking["ref"], "9876543210", source="web")
