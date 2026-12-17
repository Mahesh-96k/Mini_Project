import os
import sys
import unittest

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from app import app
from core.extensions import db
from core.seed import seed_demo_users
from models.user import User
from models.patient import Patient


class DashboardPagesTestCase(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.client = app.test_client()
        self.app_context = app.app_context()
        self.app_context.push()

        db.create_all()
        seed_demo_users()

        # Ensure patient profile for all users
        for u in User.query.all():
            pat = Patient.query.filter_by(user_id=u.user_id).first()
            if not pat:
                pat = Patient(
                    user_id=u.user_id,
                    global_pid=f"MT-P-{u.username.upper()[:8]}",
                    full_name=u.full_name or u.username,
                )
                db.session.add(pat)
        db.session.commit()

    def tearDown(self):
        self.app_context.pop()

    def _login_as(self, role):
        user = User.query.filter_by(role=role).first()
        self.assertIsNotNone(user, f"User with role {role} not found")
        with self.client.session_transaction() as sess:
            sess["user_id"] = user.user_id
            sess["username"] = user.username
            sess["role"] = user.role
            sess["full_name"] = user.full_name
            sess["email"] = user.email
            if hasattr(user, "hospital_id"):
                sess["hospital_id"] = user.hospital_id
        return user

    def test_patient_routes(self):
        self._login_as("patient")
        patient_routes = [
            "/dashboard",
            "/my-analyses",
            "/my-documents",
            "/health-manager",
            "/health-manager/blood-sugar",
            "/health-manager/blood-pressure",
            "/health-manager/heart-rate",
            "/health-manager/weight",
            "/health-manager/sleep",
            "/health-manager/temperature",
        ]
        for r in patient_routes:
            res = self.client.get(r)
            self.assertEqual(res.status_code, 200, f"Route {r} failed for patient with status {res.status_code}")
            # Ensure no Jinja stacktrace or 500 error page returned
            self.assertNotIn(b"Internal Server Error", res.data)
            self.assertNotIn(b"Traceback (most recent call last)", res.data)

    def test_admin_routes(self):
        self._login_as("admin")
        # Admin can access patient-facing pages and admin dashboard
        routes = [
            "/dashboard",
            "/my-analyses",
            "/my-documents",
            "/health-manager",
            "/admin/dashboard",
        ]
        for r in routes:
            res = self.client.get(r, follow_redirects=True)
            self.assertEqual(res.status_code, 200, f"Route {r} failed for admin with status {res.status_code}")
            self.assertNotIn(b"Internal Server Error", res.data)

    def test_reviewer_dashboard(self):
        self._login_as("reviewer")
        res = self.client.get("/reviewer/dashboard", follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(b"Internal Server Error", res.data)

    def test_hospital_staff_dashboard(self):
        self._login_as("hospital_staff")
        res = self.client.get("/hospital/dashboard", follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(b"Internal Server Error", res.data)

    def test_lab_staff_dashboard(self):
        self._login_as("lab_staff")
        res = self.client.get("/lab/dashboard", follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(b"Internal Server Error", res.data)

    def test_unauthenticated_redirects(self):
        # Without session, protected pages should redirect to login (302)
        with self.client.session_transaction() as sess:
            sess.clear()
        res = self.client.get("/dashboard")
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login", res.location)


if __name__ == "__main__":
    unittest.main()
