import os
import sys
import json
import unittest

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from app import app
from core.extensions import db
from core.seed import seed_demo_users
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField


class DashboardDataTestCase(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.client = app.test_client()
        self.app_context = app.app_context()
        self.app_context.push()

        # Ensure database tables and demo users are present
        db.create_all()
        seed_demo_users()

        # Ensure patient profile exists
        patient = User.query.filter_by(role="patient").first()
        if patient:
            pat_prof = Patient.query.filter_by(user_id=patient.user_id).first()
            if not pat_prof:
                pat_prof = Patient(
                    user_id=patient.user_id,
                    global_pid="MT-P-MAHESH5544",
                    full_name=patient.full_name,
                )
                db.session.add(pat_prof)
                db.session.commit()

    def tearDown(self):
        self.app_context.pop()

    def test_dashboard_renders_for_patient(self):
        patient = User.query.filter_by(role="patient").first()
        self.assertIsNotNone(patient)
        with self.client.session_transaction() as sess:
            sess["user_id"] = patient.user_id
            sess["username"] = patient.username
            sess["role"] = patient.role
            sess["full_name"] = patient.full_name

        res = self.client.get("/dashboard")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Patient Portal", res.data)
        self.assertIn(patient.full_name.encode("utf-8"), res.data)

    def test_api_dashboard_stats_endpoint(self):
        patient = User.query.filter_by(role="patient").first()
        self.assertIsNotNone(patient)
        with self.client.session_transaction() as sess:
            sess["user_id"] = patient.user_id
            sess["username"] = patient.username
            sess["role"] = patient.role
            sess["full_name"] = patient.full_name

        res = self.client.get("/api/dashboard/stats?range=all")
        self.assertEqual(res.status_code, 200)
        data = json.loads(res.data)
        self.assertEqual(data["status"], "success")
        self.assertIn("total_documents", data)
        self.assertIn("verified_documents", data)
        self.assertIn("tampering_alerts", data)
        self.assertIn("biomarkers", data)

    def test_role_dashboards_render(self):
        # 1. Admin
        admin = User.query.filter_by(role="admin").first()
        self.assertIsNotNone(admin)
        with self.client.session_transaction() as sess:
            sess["user_id"] = admin.user_id
            sess["username"] = admin.username
            sess["role"] = admin.role
        res_admin = self.client.get("/admin/dashboard", follow_redirects=True)
        self.assertEqual(res_admin.status_code, 200)

        # 2. Reviewer
        rev = User.query.filter_by(role="reviewer").first()
        self.assertIsNotNone(rev)
        with self.client.session_transaction() as sess:
            sess["user_id"] = rev.user_id
            sess["username"] = rev.username
            sess["role"] = rev.role
        res_rev = self.client.get("/reviewer/dashboard", follow_redirects=True)
        self.assertEqual(res_rev.status_code, 200)

        # 3. Hospital Staff
        hosp = User.query.filter_by(role="hospital_staff").first()
        self.assertIsNotNone(hosp)
        with self.client.session_transaction() as sess:
            sess["user_id"] = hosp.user_id
            sess["username"] = hosp.username
            sess["role"] = hosp.role
        res_hosp = self.client.get("/hospital/dashboard", follow_redirects=True)
        self.assertEqual(res_hosp.status_code, 200)

        # 4. Lab Staff
        lab = User.query.filter_by(role="lab_staff").first()
        self.assertIsNotNone(lab)
        with self.client.session_transaction() as sess:
            sess["user_id"] = lab.user_id
            sess["username"] = lab.username
            sess["role"] = lab.role
        res_lab = self.client.get("/lab/dashboard", follow_redirects=True)
        self.assertEqual(res_lab.status_code, 200)

    def test_health_manager_render(self):
        patient = User.query.filter_by(role="patient").first()
        self.assertIsNotNone(patient)
        with self.client.session_transaction() as sess:
            sess["user_id"] = patient.user_id
            sess["username"] = patient.username
            sess["role"] = patient.role
            sess["full_name"] = patient.full_name

        res = self.client.get("/health-manager")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Health Manager", res.data)


if __name__ == "__main__":
    unittest.main()
