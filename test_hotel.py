import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import hotel


class HotelTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = hotel.DB_PATH
        self.original_legacy_path = hotel.LEGACY_PATH
        hotel.DB_PATH = Path(self.temp_dir.name) / "hotel.sqlite3"
        hotel.LEGACY_PATH = None
        hotel.initialize()
        self.check_in = hotel.today() + timedelta(days=10)
        self.check_out = hotel.today() + timedelta(days=12)

    def tearDown(self):
        hotel.DB_PATH = self.original_db_path
        hotel.LEGACY_PATH = self.original_legacy_path
        self.temp_dir.cleanup()

    def reserve(self, room="villa", phone="9876543210", guests=5, check_in=None, check_out=None):
        return hotel.book(
            " Asha Rao ",
            phone,
            room,
            check_in or self.check_in,
            check_out or self.check_out,
            guests,
        )

    def test_availability_booking_and_international_phone_lookup(self):
        offers = hotel.availability(self.check_in, self.check_out, guests=5)
        self.assertEqual([offer["room"] for offer in offers], ["villa"])
        self.assertEqual(offers[0]["total_before_tax_inr"], 36000)

        booking = self.reserve(phone="+91 98765 43210")
        self.assertEqual(booking["name"], "Asha Rao")
        self.assertEqual(booking["status"], "confirmed")
        self.assertEqual(hotel.find(booking["ref"], "9876543210")["ref"], booking["ref"])

    def test_inventory_is_checked_inside_booking_transaction(self):
        self.reserve(phone="9876543210")
        self.reserve(phone="9876543211")
        self.assertEqual(hotel.availability(self.check_in, self.check_out, guests=5), [])
        with self.assertRaises(hotel.ConflictError):
            self.reserve(phone="9876543212")

    def test_concurrent_requests_cannot_overbook_inventory(self):
        def try_booking(index):
            try:
                self.reserve(phone=f"98765432{index:02d}")
                return True
            except hotel.ConflictError:
                return False

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(try_booking, range(8)))
        self.assertEqual(sum(results), 2)

    def test_checkout_day_is_not_an_overlap(self):
        middle = self.check_in + timedelta(days=1)
        self.reserve(check_in=self.check_in, check_out=middle)
        self.assertTrue(hotel.availability(middle, self.check_out, guests=5))

    def test_invalid_phone_name_room_and_dates_are_rejected(self):
        invalid_phones = ("call me 9876543210", "+1 9876543210", "1234567890", "987654321")
        for phone in invalid_phones:
            with self.subTest(phone=phone), self.assertRaises(hotel.HotelError):
                self.reserve(phone=phone)

        with self.assertRaises(hotel.HotelError):
            hotel.book("12345", "9876543210", "family", self.check_in, self.check_out, 2)
        with self.assertRaises(hotel.HotelError):
            hotel.book("Asha", "9876543210", "penthouse", self.check_in, self.check_out, 2)
        with self.assertRaises(hotel.HotelError):
            hotel.availability("20270105", self.check_out, guests=2)

    def test_guest_capacity_and_stay_limits(self):
        self.assertEqual(hotel.availability(self.check_in, self.check_out, guests=7), [])
        with self.assertRaises(hotel.HotelError):
            hotel.availability(self.check_in, self.check_out, guests=0)
        with self.assertRaises(hotel.HotelError):
            hotel.availability(self.check_in, self.check_in, guests=1)
        with self.assertRaises(hotel.HotelError):
            hotel.availability(self.check_in, self.check_in + timedelta(days=31), guests=1)

    def test_cancel_is_soft_deleted_and_releases_inventory(self):
        booking = self.reserve()
        self.assertEqual(
            hotel.cancel(booking["ref"], booking["phone"]),
            f"Cancelled {booking['ref']}.",
        )
        self.assertEqual(hotel.find(booking["ref"], booking["phone"])["status"], "cancelled")
        self.assertTrue(hotel.availability(self.check_in, self.check_out, guests=5))
        with self.assertRaises(hotel.ConflictError):
            hotel.cancel(booking["ref"], booking["phone"])

    def test_cancellation_within_48_hours_is_rejected(self):
        booking = self.reserve(
            check_in=hotel.today() + timedelta(days=1),
            check_out=hotel.today() + timedelta(days=3),
        )
        with self.assertRaisesRegex(hotel.ConflictError, "Within 48 hours"):
            hotel.cancel(booking["ref"], booking["phone"])

    def test_dashboard_masks_phone_and_filters_records(self):
        booking = self.reserve()
        dashboard = hotel.dashboard_state(self.check_in, search=booking["ref"])
        self.assertEqual(dashboard["summary"]["confirmed"], 1)
        self.assertEqual(dashboard["bookings"][0]["phone"], "••••••3210")
        self.assertEqual(
            hotel.dashboard_state(self.check_in, search="no-such-booking")["bookings"],
            [],
        )

    def test_legacy_json_is_imported_once(self):
        hotel.DB_PATH = Path(self.temp_dir.name) / "legacy.sqlite3"
        legacy_path = Path(self.temp_dir.name) / "bookings.json"
        legacy_path.write_text(
            json.dumps(
                [
                    {
                        "ref": "AGABC123",
                        "name": "Legacy Guest",
                        "phone": "9876543210",
                        "room": "family",
                        "check_in": self.check_in.isoformat(),
                        "check_out": self.check_out.isoformat(),
                        "guests": 2,
                        "total_before_tax_inr": 19000,
                    }
                ]
            ),
            encoding="utf-8",
        )
        hotel.LEGACY_PATH = legacy_path
        hotel.initialize()
        hotel.initialize()
        bookings = hotel.dashboard_state(self.check_in)["bookings"]
        self.assertEqual(len(bookings), 1)
        self.assertEqual(bookings[0]["source"], "legacy")


if __name__ == "__main__":
    unittest.main()
