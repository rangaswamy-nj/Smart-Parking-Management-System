from io import BytesIO
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from app import create_app


class ParkingAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE": str(Path(self.temporary_directory.name) / "test.sqlite3"),
                "VEHICLE_MODEL_PATH": str(
                    Path(self.temporary_directory.name) / "missing-vehicle.pt"
                ),
                "PLATE_MODEL_PATH": str(
                    Path(self.temporary_directory.name) / "missing-plate.pt"
                ),
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_dashboard_opens_directly_without_login(self) -> None:
        self.assertEqual(self.client.get("/login").status_code, 404)
        response = self.client.get("/api/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["stats"]["total"], 12)
        dashboard_page = self.client.get("/")
        self.assertEqual(dashboard_page.status_code, 200)
        self.assertIn(b"Advance bookings", dashboard_page.data)
        self.assertNotIn(b"Sign in", dashboard_page.data)
        static_script = self.client.get("/static/app.js")
        self.assertEqual(static_script.status_code, 200)
        static_script.close()

    def test_entry_payment_releases_slot_and_generates_ticket(self) -> None:
        response = self.client.post(
            "/api/entries", json={"plate": "ka 01 ab 1234", "vehicle_type": "car"}
        )
        self.assertEqual(response.status_code, 201)
        entry = response.json["entry"]
        self.assertEqual(entry["plate"], "KA01AB1234")
        self.assertTrue(entry["direction"])

        payment = self.client.post(f"/api/entries/{entry['id']}/pay")
        self.assertEqual(payment.status_code, 200)
        ticket = payment.json["ticket"]
        self.assertTrue(ticket["code"].startswith("SP-"))
        self.assertEqual(ticket["amount"], 40)
        self.assertGreaterEqual(ticket["duration_hours"], 1)

        dashboard = self.client.get("/api/dashboard").json
        self.assertEqual(dashboard["stats"]["available"], 12)
        self.assertEqual(dashboard["stats"]["occupied"], 0)
        self.assertEqual(dashboard["history"][0]["plate"], "KA01AB1234")

        repeat_visit = self.client.post(
            "/api/entries", json={"plate": "KA01AB1234", "vehicle_type": "car"}
        )
        self.assertEqual(repeat_visit.status_code, 201)
        repeat_payment = self.client.post(
            f"/api/entries/{repeat_visit.json['entry']['id']}/pay"
        )
        self.assertEqual(repeat_payment.status_code, 200)
        self.assertEqual(len(self.client.get("/api/dashboard").json["history"]), 2)

    def test_booking_payment_checkin_and_plate_search(self) -> None:
        start = (datetime.now() + timedelta(minutes=2)).isoformat(timespec="minutes")
        response = self.client.post(
            "/api/bookings",
            json={
                "plate": "KA05CD6789",
                "vehicle_type": "bike",
                "starts_at": start,
                "hours": 2,
            },
        )
        self.assertEqual(response.status_code, 201)
        booking_id = response.json["booking"]["id"]
        self.assertEqual(response.json["booking"]["amount"], 40)

        payment = self.client.post(f"/api/bookings/{booking_id}/pay")
        self.assertEqual(payment.status_code, 200)
        self.assertTrue(payment.json["ticket"]["code"].startswith("SP-"))
        too_early = self.client.post(f"/api/bookings/{booking_id}/check-in")
        self.assertEqual(too_early.status_code, 409)

        database = sqlite3.connect(self.app.config["DATABASE"])
        try:
            database.execute(
                "UPDATE bookings SET starts_at = ? WHERE id = ?",
                ((datetime.now() - timedelta(minutes=1)).isoformat(timespec="minutes"), booking_id),
            )
            database.commit()
        finally:
            database.close()
        check_in = self.client.post(f"/api/bookings/{booking_id}/check-in")
        self.assertEqual(check_in.status_code, 200)

        results = self.client.get("/api/search?plate=ka05").json["results"]
        self.assertEqual({row["record_type"] for row in results}, {"entry", "booking"})
        dashboard = self.client.get("/api/dashboard").json
        self.assertEqual(dashboard["stats"]["occupied"], 1)
        self.assertEqual(dashboard["stats"]["reserved"], 0)
        checkout = self.client.post(f"/api/entries/{check_in.json['entry_id']}/pay")
        self.assertEqual(checkout.status_code, 200)
        self.assertEqual(
            self.client.get("/api/dashboard").json["stats"]["available"], 12
        )
        results = self.client.get("/api/search?plate=ka05").json["results"]
        self.assertTrue(
            any(
                row["record_type"] == "booking" and row["status"] == "completed"
                for row in results
            )
        )

    def test_rejects_invalid_vehicle_and_unavailable_slot(self) -> None:
        invalid = self.client.post(
            "/api/entries", json={"plate": "KA01AB1234", "vehicle_type": "truck"}
        )
        self.assertEqual(invalid.status_code, 400)

        self.client.post(
            "/api/entries", json={"plate": "KA01AB1234", "vehicle_type": "car"}
        )
        conflict = self.client.post(
            "/api/entries", json={"plate": "KA02AB1234", "vehicle_type": "car", "slot_id": "C-01"}
        )
        self.assertEqual(conflict.status_code, 409)

    def test_video_scan_assigns_available_slot_from_recognition(self) -> None:
        detection = {
            "vehicle_type": "bike",
            "plate": "KA09XY1234",
            "confidence": 0.94,
            "frames_confirmed": 3,
        }
        with patch("app.scan_video", return_value=detection) as scan:
            response = self.client.post(
                "/api/arrivals/scan",
                data={"media": (BytesIO(b"video"), "entrance.mp4")},
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 201)
        scan.assert_called_once_with(
            b"video",
            ".mp4",
            self.app.config["VEHICLE_MODEL_PATH"],
            self.app.config["PLATE_MODEL_PATH"],
        )
        self.assertEqual(response.json["arrival"]["plate"], "KA09XY1234")
        self.assertEqual(response.json["arrival"]["vehicle_type"], "bike")
        self.assertEqual(response.json["arrival"]["slot_id"], "B-01")
        self.assertFalse(response.json["arrival"]["reserved"])
        self.assertEqual(self.client.get("/api/dashboard").json["stats"]["occupied"], 1)

    def test_live_camera_frame_assigns_available_slot(self) -> None:
        with patch(
            "app.scan_image",
            return_value={
                "vehicle_type": "car",
                "plate": "KA04MN9876",
                "confidence": 0.88,
                "frames_confirmed": 1,
            },
        ) as scan:
            response = self.client.post(
                "/api/arrivals/scan",
                data={"media": (BytesIO(b"jpeg"), "camera.jpg")},
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 201)
        scan.assert_called_once_with(
            b"jpeg",
            self.app.config["VEHICLE_MODEL_PATH"],
            self.app.config["PLATE_MODEL_PATH"],
        )
        self.assertEqual(response.json["arrival"]["slot_id"], "C-01")

    def test_video_scan_routes_reserved_vehicle_to_reserved_space(self) -> None:
        booking = self.client.post(
            "/api/bookings",
            json={
                "plate": "KA08PQ4567",
                "vehicle_type": "car",
                "starts_at": (datetime.now() + timedelta(hours=1)).isoformat(timespec="minutes"),
                "hours": 2,
            },
        )
        self.assertEqual(booking.status_code, 201)
        booking_id = booking.json["booking"]["id"]
        self.client.post(f"/api/bookings/{booking_id}/pay")

        with patch(
            "app.scan_video",
            return_value={
                "vehicle_type": "car",
                "plate": "KA08PQ4567",
                "confidence": 0.91,
                "frames_confirmed": 4,
            },
        ):
            response = self.client.post(
                "/api/arrivals/scan",
                data={"media": (BytesIO(b"video"), "entrance.mp4")},
                content_type="multipart/form-data",
            )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json["arrival"]["reserved"])
        self.assertEqual(response.json["arrival"]["slot_id"], booking.json["booking"]["slot_id"])
        self.assertEqual(response.json["arrival"]["direction"], booking.json["booking"]["direction"])

        exit_payment = self.client.post(
            f"/api/entries/{response.json['arrival']['id']}/pay"
        )
        self.assertEqual(exit_payment.status_code, 200)
        self.assertEqual(exit_payment.json["ticket"]["amount"], 0)
        self.assertEqual(exit_payment.json["ticket"]["prepaid_hours"], 2)

    def test_video_scan_reports_missing_models_without_creating_entry(self) -> None:
        response = self.client.post(
            "/api/arrivals/scan",
            data={"media": (BytesIO(b"video"), "entrance.mp4")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 503)
        self.assertIn("models", response.json["error"])
        self.assertEqual(self.client.get("/api/dashboard").json["stats"]["occupied"], 0)

    def test_video_scan_rejects_unsupported_media(self) -> None:
        response = self.client.post(
            "/api/arrivals/scan",
            data={"media": (BytesIO(b"data"), "entrance.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
