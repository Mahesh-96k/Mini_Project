import os
import sys
import unittest
from unittest.mock import patch

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from app import app
from core.extensions import db
from core.seed import seed_demo_users
from models.user import User
from models.patient import Patient


class HealthManagerTestCase(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.client = app.test_client()
        self.app_context = app.app_context()
        self.app_context.push()

        db.create_all()
        seed_demo_users()

        # Ensure patient user & profile
        self.patient = User.query.filter_by(role="patient").first()
        self.assertIsNotNone(self.patient)

        self.patient_profile = Patient.query.filter_by(user_id=self.patient.user_id).first()
        if not self.patient_profile:
            self.patient_profile = Patient(
                user_id=self.patient.user_id,
                global_pid="MT-P-HEALTHMAN01",
                full_name=self.patient.full_name,
            )
            db.session.add(self.patient_profile)
            db.session.commit()

        # Login session
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient.user_id
            sess["username"] = self.patient.username
            sess["role"] = self.patient.role
            sess["full_name"] = self.patient.full_name
            sess["email"] = self.patient.email

    def tearDown(self):
        self.app_context.pop()

    def test_health_manager_home_renders(self):
        res = self.client.get("/health-manager")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Download Full History", res.data)
        self.assertIn(b"Download Custom Report", res.data)
        self.assertIn(b"Send Report to My Email", res.data)

    def test_add_blood_sugar_entry(self):
        post_data = {
            "measurement_type": "fasting",
            "value": "95.5",
            "recorded_at": "2026-11-21T08:00",
            "context": "Fasting before breakfast",
        }
        res = self.client.post("/health-manager/blood-sugar", data=post_data, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"95.5", res.data)

    def test_add_blood_pressure_entry(self):
        post_data = {
            "systolic": "120",
            "diastolic": "80",
            "recorded_at": "2026-11-21T09:00",
            "context": "Normal checkup",
        }
        res = self.client.post("/health-manager/blood-pressure", data=post_data, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"120", res.data)
        self.assertIn(b"80", res.data)

    def test_add_sleep_entry_with_ended_at_and_awake_minutes(self):
        post_data = {
            "sleep_start": "2026-11-20T22:30",
            "wake_up": "2026-11-21T06:30",
            "awake_minutes": "20",
            "context": "Deep restful sleep",
        }
        res = self.client.post("/health-manager/sleep", data=post_data, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Sleep session saved successfully", res.data)

    def test_add_temperature_entry(self):
        post_data = {
            "value": "37.0",
            "recorded_at": "2026-11-21T10:00",
            "context": "Morning baseline",
        }
        res = self.client.post("/health-manager/temperature", data=post_data, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"37", res.data)

    def test_download_full_health_history_pdf(self):
        # First ensure at least one measurement is present
        self.client.post("/health-manager/blood-sugar", data={
            "measurement_type": "fasting",
            "value": "100.0",
            "recorded_at": "2026-11-21T08:00",
            "context": "Baseline check",
        })

        res = self.client.get("/health-manager/history/pdf")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.mimetype, "application/pdf")
        self.assertTrue(len(res.data) > 1000)

    def test_download_custom_health_report_pdf(self):
        # Insert known reading
        self.client.post("/health-manager/blood-pressure", data={
            "systolic": "118",
            "diastolic": "78",
            "recorded_at": "2026-11-21T09:30",
            "context": "Office check",
        })

        form_data = {
            "categories": ["blood_pressure"],
            "date_range": "all_time",
            "delivery_method": "download",
        }
        res = self.client.post("/health-manager/custom-report/pdf", data=form_data)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.mimetype, "application/pdf")

    @patch("app.send_health_report_email")
    def test_email_custom_health_report(self, mock_email):
        mock_email.return_value = (True, "Delivered successfully")

        # Insert known reading
        self.client.post("/health-manager/blood-pressure", data={
            "systolic": "122",
            "diastolic": "82",
            "recorded_at": "2026-11-21T11:00",
            "context": "Email test check",
        })

        form_data = {
            "categories": ["blood_pressure"],
            "date_range": "all_time",
            "delivery_method": "email",
        }
        res = self.client.post("/health-manager/custom-report/pdf", data=form_data, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(mock_email.called)
        self.assertIn(b"securely emailed", res.data)

    def test_custom_report_no_data_friendly_message(self):
        # Request category with no readings (e.g. weight in future or when empty)
        form_data = {
            "categories": ["weight"],
            "date_range": "last_7_days",
            "delivery_method": "download",
        }
        res = self.client.post("/health-manager/custom-report/pdf", data=form_data, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        # Should redirect to health_manager with a friendly message
        self.assertTrue(
            b"No health measurement records found" in res.data or
            b"Health Records Manager" in res.data
        )


if __name__ == "__main__":
    unittest.main()
