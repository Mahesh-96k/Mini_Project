import os
import sys
import unittest
import tempfile
from datetime import datetime, date, timedelta

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask, session
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, DuplicateRecord, TamperRecord, VerificationCase
from models.notification import Notification

from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from routes.verification_routes import verify_bp
from routes.patient_routes import patient_bp

from services.patient_service import (
    get_patient_timeline,
    get_patient_lab_trends,
    get_patient_prescriptions,
    get_patient_diagnoses,
    check_patient_access,
    normalize_test_name,
    extract_numeric_value,
)


class PatientTimelineTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "patient-timeline-test-secret"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(dup_bp)
        self.app.register_blueprint(tamper_bp)
        self.app.register_blueprint(verify_bp)
        self.app.register_blueprint(patient_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        # Temporary dummy report file for download testing
        self.temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        self.temp_file.write(b"%PDF-1.4 Fake Medical Report Content for MediTrust Testing")
        self.temp_file.close()

        with self.app.app_context():
            db.create_all()

            # Seed Admin
            self.admin = User(
                username="admin_tim",
                email="admin_tim@meditrust.org",
                role="admin",
                full_name="Admin Tim",
                is_active=True,
            )
            self.admin.set_password("AdminPass123#")

            # Seed Reviewer
            self.reviewer = User(
                username="dr_sharma",
                email="sharma@meditrust.org",
                role="reviewer",
                full_name="Dr. Sharma MD",
                is_active=True,
            )
            self.reviewer.set_password("ReviewerPass123#")

            # Seed Patient User 1
            self.patient_u1 = User(
                username="patient_arun",
                email="arun@example.com",
                role="patient",
                full_name="Arun Verma",
                is_active=True,
            )
            self.patient_u1.set_password("PatientPass123#")

            # Seed Patient User 2
            self.patient_u2 = User(
                username="patient_deepa",
                email="deepa@example.com",
                role="patient",
                full_name="Deepa Nair",
                is_active=True,
            )
            self.patient_u2.set_password("PatientPass123#")

            db.session.add_all([self.admin, self.reviewer, self.patient_u1, self.patient_u2])
            db.session.commit()

            # Seed Patient Profiles
            self.pat1 = Patient(
                user_id=self.patient_u1.user_id,
                global_pid="PID-ARUN-001",
                full_name="Arun Verma",
                date_of_birth=date(1990, 4, 15),
                gender="Male",
                blood_group="B+",
                allergies="Penicillin",
                chronic_conditions="Type 2 Diabetes",
            )
            self.pat2 = Patient(
                user_id=self.patient_u2.user_id,
                global_pid="PID-DEEPA-002",
                full_name="Deepa Nair",
                date_of_birth=date(1994, 8, 22),
                gender="Female",
                blood_group="A+",
            )
            db.session.add_all([self.pat1, self.pat2])
            db.session.commit()

            self.pat1_id = self.pat1.patient_id
            self.pat2_id = self.pat2.patient_id
            self.u1_id = self.patient_u1.user_id
            self.u2_id = self.patient_u2.user_id
            self.rev_id = self.reviewer.user_id
            self.admin_id = self.admin.user_id

            # Seed Document 1 for Patient 1: Baseline Lab Report (Glucose 95)
            self.doc1 = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="lab_report",
                original_filename="cbc_glucose_baseline.pdf",
                stored_filename="stored_doc1.pdf",
                file_path=self.temp_file.name,
                file_size_bytes=52000,
                mime_type="application/pdf",
                sha256_hash="hash_doc1_abc123",
                verification_status="verified",
                upload_timestamp=datetime(2026, 1, 10, 10, 30),
            )
            db.session.add(self.doc1)
            db.session.commit()

            f1 = ExtractedField(
                document_id=self.doc1.document_id,
                field_category="lab_test",
                field_name="fasting_glucose",
                field_label="Fasting Blood Sugar",
                extracted_value="95 mg/dL",
                unit="mg/dL",
                reference_range="70 - 100",
                confidence=0.96,
            )
            f2 = ExtractedField(
                document_id=self.doc1.document_id,
                field_category="lab_test",
                field_name="hemoglobin",
                field_label="Hemoglobin (Hb)",
                extracted_value="14.2 g/dL",
                unit="g/dL",
                reference_range="13.0 - 17.0",
                confidence=0.98,
            )
            f3 = ExtractedField(
                document_id=self.doc1.document_id,
                field_category="doctor",
                field_name="doctor_name",
                field_label="Attending Doctor",
                extracted_value="Dr. K. Patel",
                confidence=0.95,
            )
            db.session.add_all([f1, f2, f3])
            db.session.commit()

            # Seed Document 2 for Patient 1: Follow-up Lab Report (Glucose 115)
            self.doc2 = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="lab_report",
                original_filename="followup_glucose_march.pdf",
                stored_filename="stored_doc2.pdf",
                file_path=self.temp_file.name,
                file_size_bytes=48000,
                mime_type="application/pdf",
                sha256_hash="hash_doc2_def456",
                verification_status="pending",
                upload_timestamp=datetime(2026, 3, 15, 11, 0),
            )
            db.session.add(self.doc2)
            db.session.commit()

            f4 = ExtractedField(
                document_id=self.doc2.document_id,
                field_category="lab_test",
                field_name="fasting_glucose",
                field_label="Fasting Blood Sugar",
                extracted_value="115 mg/dL",
                unit="mg/dL",
                reference_range="70 - 100",
                confidence=0.94,
            )
            db.session.add(f4)
            db.session.commit()

            # Seed Document 3 for Patient 1: Prescription
            self.doc3 = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="prescription",
                original_filename="metformin_prescription.pdf",
                stored_filename="stored_doc3.pdf",
                file_path=self.temp_file.name,
                file_size_bytes=35000,
                mime_type="application/pdf",
                sha256_hash="hash_doc3_ghi789",
                verification_status="verified",
                upload_timestamp=datetime(2026, 3, 16, 14, 0),
            )
            db.session.add(self.doc3)
            db.session.commit()

            f5 = ExtractedField(
                document_id=self.doc3.document_id,
                field_category="prescription",
                field_name="medicine_1",
                field_label="Prescription Item",
                extracted_value="Tab Metformin 500mg - Once daily with meals",
                confidence=0.92,
            )
            f6 = ExtractedField(
                document_id=self.doc3.document_id,
                field_category="doctor",
                field_name="doctor_name",
                field_label="Prescribing Physician",
                extracted_value="Dr. R. Sharma",
                confidence=0.97,
            )
            db.session.add_all([f5, f6])
            db.session.commit()

            self.doc1_id = self.doc1.document_id
            self.doc2_id = self.doc2.document_id
            self.doc3_id = self.doc3.document_id

    def tearDown(self):
        try:
            if os.path.exists(self.temp_file.name):
                os.remove(self.temp_file.name)
        except Exception:
            pass

        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -----------------------------------------------------------------
    # Test 1: Timeline Event Aggregation
    # -----------------------------------------------------------------
    def test_01_timeline_event_aggregation(self):
        with self.app.app_context():
            events = get_patient_timeline(self.pat1_id)
            self.assertIsNotNone(events)
            self.assertEqual(len(events), 3)

            # Check chronological sort (newest first: March 16 -> March 15 -> Jan 10)
            self.assertEqual(events[0]["document_type"], "prescription")
            self.assertEqual(events[1]["document_type"], "lab_report")
            self.assertEqual(events[2]["document_type"], "lab_report")

            # Check extracted lab tests on baseline report
            baseline = events[2]
            self.assertEqual(len(baseline["lab_tests"]), 2)
            self.assertEqual(baseline["lab_tests"][0]["label"], "Fasting Blood Sugar")
            self.assertEqual(baseline["lab_tests"][0]["value"], "95 mg/dL")
            self.assertEqual(baseline["doctor"], "Dr. K. Patel")

    # -----------------------------------------------------------------
    # Test 2: Timeline Filtering by Event Type
    # -----------------------------------------------------------------
    def test_02_timeline_filtering(self):
        with self.app.app_context():
            # Filter lab_report only
            lab_events = get_patient_timeline(self.pat1_id, event_type="lab_report")
            self.assertEqual(len(lab_events), 2)
            for ev in lab_events:
                self.assertEqual(ev["document_type"], "lab_report")

            # Filter prescription only
            rx_events = get_patient_timeline(self.pat1_id, event_type="prescription")
            self.assertEqual(len(rx_events), 1)
            self.assertEqual(rx_events[0]["document_type"], "prescription")

            # Filter date range (March 2026 only)
            march_events = get_patient_timeline(
                self.pat1_id,
                date_from=datetime(2026, 3, 1),
                date_to=datetime(2026, 3, 31, 23, 59, 59),
            )
            self.assertEqual(len(march_events), 2)

    # -----------------------------------------------------------------
    # Test 3: Biomarker Numerical Trends (Longitudinal Progression)
    # -----------------------------------------------------------------
    def test_03_biomarker_numerical_trends(self):
        with self.app.app_context():
            trends = get_patient_lab_trends(self.pat1_id)
            self.assertIn("Fasting Blood Sugar", trends)
            sugar_trend = trends["Fasting Blood Sugar"]

            # Should contain 2 points: 95.0 and 115.0 chronologically
            pts = sugar_trend["data_points"]
            self.assertEqual(len(pts), 2)
            self.assertEqual(pts[0]["value"], 95.0)
            self.assertEqual(pts[1]["value"], 115.0)
            self.assertEqual(sugar_trend["unit"], "mg/dL")

            # Hemoglobin should have 1 point: 14.2
            self.assertIn("Hemoglobin (Hb)", trends)
            hb_trend = trends["Hemoglobin (Hb)"]
            self.assertEqual(len(hb_trend["data_points"]), 1)
            self.assertEqual(hb_trend["data_points"][0]["value"], 14.2)

    # -----------------------------------------------------------------
    # Test 4: Prescription Extraction
    # -----------------------------------------------------------------
    def test_04_prescriptions_and_diagnoses_extraction(self):
        with self.app.app_context():
            prescriptions = get_patient_prescriptions(self.pat1_id)
            self.assertEqual(len(prescriptions), 1)
            rx = prescriptions[0]
            self.assertEqual(rx["doctor"], "Dr. R. Sharma")
            self.assertIn("Tab Metformin 500mg", rx["medications"][0])

    # -----------------------------------------------------------------
    # Test 5: RBAC Authorization on Patient Timeline
    # -----------------------------------------------------------------
    def test_05_rbac_patient_timeline_access(self):
        # 1. Unauthenticated request -> redirects to login
        res = self.client.get(f"/patients/{self.pat1_id}/timeline")
        self.assertEqual(res.status_code, 302)
        self.assertIn("/auth/login", res.headers["Location"])

        # 2. Patient 1 accessing Patient 1's timeline -> HTTP 200
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "patient_arun"
            sess["role"] = "patient"

        res_p1 = self.client.get(f"/patients/{self.pat1_id}/timeline")
        self.assertEqual(res_p1.status_code, 200)
        self.assertIn(b"Arun Verma", res_p1.data)
        self.assertIn(b"Fasting Blood Sugar", res_p1.data)

        # 3. Patient 1 attempting to access Patient 2's timeline -> HTTP 403 Forbidden
        res_p1_p2 = self.client.get(f"/patients/{self.pat2_id}/timeline")
        self.assertEqual(res_p1_p2.status_code, 403)

        # 4. Reviewer accessing Patient 1's timeline -> HTTP 200
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["username"] = "dr_sharma"
            sess["role"] = "reviewer"

        res_rev = self.client.get(f"/patients/{self.pat1_id}/timeline")
        self.assertEqual(res_rev.status_code, 200)
        self.assertIn(b"Arun Verma", res_rev.data)

    # -----------------------------------------------------------------
    # Test 6: Secure Document Download & Audit Logging
    # -----------------------------------------------------------------
    def test_06_secure_document_download(self):
        # 1. Patient 1 downloads their own report -> HTTP 200 with PDF content
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "patient_arun"
            sess["role"] = "patient"

        res_dl = self.client.get(f"/patients/documents/{self.doc1_id}/download")
        self.assertEqual(res_dl.status_code, 200)
        self.assertIn(b"%PDF-1.4 Fake Medical Report Content", res_dl.data)

        # Verify audit log was created
        with self.app.app_context():
            audit = AuditTrailLog.query.filter_by(action_type="DOCUMENT_DOWNLOAD").first()
            self.assertIsNotNone(audit)
            self.assertEqual(audit.user_id, self.u1_id)
            self.assertIn("cbc_glucose_baseline.pdf", audit.details)

        # 2. Patient 2 attempting to download Patient 1's report -> HTTP 403 Forbidden
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u2_id
            sess["username"] = "patient_deepa"
            sess["role"] = "patient"

        res_forbidden = self.client.get(f"/patients/documents/{self.doc1_id}/download")
        self.assertEqual(res_forbidden.status_code, 403)

        # 3. Reviewer downloading Patient 1's report -> HTTP 200
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["username"] = "dr_sharma"
            sess["role"] = "reviewer"

        res_rev_dl = self.client.get(f"/patients/documents/{self.doc1_id}/download")
        self.assertEqual(res_rev_dl.status_code, 200)

    # -----------------------------------------------------------------
    # Test 7: Trends JSON API Endpoint
    # -----------------------------------------------------------------
    def test_07_trends_api_endpoint(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "patient_arun"
            sess["role"] = "patient"

        res_api = self.client.get(f"/patients/api/{self.pat1_id}/trends-data")
        self.assertEqual(res_api.status_code, 200)
        data = res_api.get_json()
        self.assertIn("Fasting Blood Sugar", data)
        self.assertEqual(len(data["Fasting Blood Sugar"]["data_points"]), 2)

    # -----------------------------------------------------------------
    # Test 8: My Timeline Shortcut
    # -----------------------------------------------------------------
    def test_08_patient_my_timeline_redirect(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "patient_arun"
            sess["role"] = "patient"

        res_redirect = self.client.get("/patients/my-timeline")
        self.assertEqual(res_redirect.status_code, 302)
        self.assertIn(f"/patients/{self.pat1_id}/timeline", res_redirect.headers["Location"])

    def test_09_diagnosis_history_report_date_and_consistency(self):
        """Tests Diagnosis History view & API, multi-format report date parsing, and cross-report identity consistency."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "patient_arun"
            sess["role"] = "patient"

        # 1. Diagnosis history HTML route & JSON API
        res_dx = self.client.get(f"/patients/{self.pat1_id}/diagnoses")
        self.assertEqual(res_dx.status_code, 200)
        self.assertIn(b"Diagnosis History", res_dx.data)

        res_dx_api = self.client.get(f"/patients/api/{self.pat1_id}/diagnoses")
        self.assertEqual(res_dx_api.status_code, 200)
        self.assertTrue(res_dx_api.get_json()["success"])

        # 2. Cross-report patient information consistency API (clean baseline)
        res_cons = self.client.get(f"/patients/api/{self.pat1_id}/consistency")
        self.assertEqual(res_cons.status_code, 200)
        self.assertTrue(res_cons.get_json()["is_consistent"])

        # 3. Add a mismatched patient_name field + DD/MM/YYYY clinical date on a doc and verify detection
        with self.app.app_context():
            from services.patient_service import parse_clinical_report_date, check_patient_cross_report_consistency
            self.assertEqual(parse_clinical_report_date("24/11/2026").strftime("%Y-%m-%d"), "2026-11-24")
            db.session.add(ExtractedField(
                document_id=self.doc1_id,
                field_category="patient",
                field_name="patient_name",
                field_label="Patient Name",
                extracted_value="Completely Different Person",
                confidence=0.95,
            ))
            db.session.commit()
            cons_after = check_patient_cross_report_consistency(self.pat1_id)
            self.assertFalse(cons_after["is_consistent"])
            self.assertEqual(cons_after["discrepancy_count"], 1)


if __name__ == "__main__":
    unittest.main()
