import os
import sys
import unittest
from datetime import datetime, date, timedelta

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask, session
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, TamperRecord
from models.lab_quality import LabFacility, LabDeltaCheckLog

from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.risk_routes import risk_bp
from routes.lab_quality_routes import lab_quality_bp

from services.lab_quality_service import (
    get_or_create_facility,
    perform_delta_checks,
    update_lab_quality_metrics,
)


class LabQualityTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "lab-quality-test-secret-key-13"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(risk_bp)
        self.app.register_blueprint(lab_quality_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Admin
            self.u_admin = User(
                username="admin_pathologist",
                email="pathologist@meditrust.org",
                full_name="Dr. Rashmi Desai",
                role="admin",
                is_active=True,
            )
            self.u_admin.set_password("AdminPass123!")

            # Seed Patient User
            self.u_patient = User(
                username="anil_patient",
                email="anil@example.com",
                full_name="Anil Joshi",
                role="patient",
                is_active=True,
            )
            self.u_patient.set_password("PatientPass123!")

            db.session.add_all([self.u_admin, self.u_patient])
            db.session.commit()

            # Seed Patient Profile
            self.patient = Patient(
                user_id=self.u_patient.user_id,
                full_name="Anil Joshi",
                global_pid="PAT-ANI-101",
                date_of_birth=date(1985, 3, 22),
                gender="male",
            )
            db.session.add(self.patient)
            db.session.commit()

            # Base Document 1 (Uploaded yesterday)
            t_base = datetime(2026, 11, 10, 9, 0)
            self.doc_day1 = MedicalDocument(
                uploader_id=self.u_admin.user_id,
                patient_id=self.patient.patient_id,
                original_filename="Anil_Electrolytes_Day1.pdf",
                stored_filename="anil_elec_d1.pdf",
                file_path="uploads/anil_elec_d1.pdf",
                mime_type="application/pdf",
                file_size_bytes=14200,
                sha256_hash="1111222233334444555566667777888899990000aaaabbbbccccddddeeeeffff",
                document_type="lab_report",
                upload_timestamp=t_base,
                processing_status="completed",
                verification_status="verified",
            )
            db.session.add(self.doc_day1)
            db.session.commit()

            # Extracted Fields for Doc 1
            f1_k = ExtractedField(
                document_id=self.doc_day1.document_id,
                field_category="lab_test",
                field_name="potassium",
                field_label="Serum Potassium",
                extracted_value="4.1",
                unit="mmol/L",
                reference_range="3.5 - 5.1",
                confidence=0.98,
            )
            f1_na = ExtractedField(
                document_id=self.doc_day1.document_id,
                field_category="lab_test",
                field_name="sodium",
                field_label="Serum Sodium",
                extracted_value="140.0",
                unit="mmol/L",
                reference_range="135 - 145",
                confidence=0.97,
            )
            f1_hosp = ExtractedField(
                document_id=self.doc_day1.document_id,
                field_category="hospital",
                field_name="hospital_name",
                field_label="Hospital / Clinic Name",
                extracted_value="Metropolis Healthcare Diagnostics",
                confidence=0.99,
            )
            db.session.add_all([f1_k, f1_na, f1_hosp])
            db.session.commit()

            # Follow-up Document 2 (Normal physiological evolution, 12 hours later)
            t_normal = t_base + timedelta(hours=12)
            self.doc_day2_normal = MedicalDocument(
                uploader_id=self.u_admin.user_id,
                patient_id=self.patient.patient_id,
                original_filename="Anil_Electrolytes_Day2_Normal.pdf",
                stored_filename="anil_elec_d2_norm.pdf",
                file_path="uploads/anil_elec_d2_norm.pdf",
                mime_type="application/pdf",
                file_size_bytes=14500,
                sha256_hash="222233334444555566667777888899990000aaaabbbbccccddddeeeeffff1111",
                document_type="lab_report",
                upload_timestamp=t_normal,
                processing_status="completed",
                verification_status="verified",
            )
            db.session.add(self.doc_day2_normal)
            db.session.commit()

            f2_norm_k = ExtractedField(
                document_id=self.doc_day2_normal.document_id,
                field_category="lab_test",
                field_name="potassium",
                field_label="Serum Potassium",
                extracted_value="4.3",  # +4.8% delta (Normal)
                unit="mmol/L",
                reference_range="3.5 - 5.1",
                confidence=0.98,
            )
            db.session.add(f2_norm_k)
            db.session.commit()

            # Follow-up Document 3 (Acute Delta Violation, 24 hours later: potassium jumps to 6.8 mmol/L)
            t_acute = t_base + timedelta(hours=24)
            self.doc_day2_acute = MedicalDocument(
                uploader_id=self.u_admin.user_id,
                patient_id=self.patient.patient_id,
                original_filename="Anil_Electrolytes_Day2_Acute.pdf",
                stored_filename="anil_elec_d2_acute.pdf",
                file_path="uploads/anil_elec_d2_acute.pdf",
                mime_type="application/pdf",
                file_size_bytes=14600,
                sha256_hash="33334444555566667777888899990000aaaabbbbccccddddeeeeffff11112222",
                document_type="lab_report",
                upload_timestamp=t_acute,
                processing_status="completed",
                verification_status="pending",
            )
            db.session.add(self.doc_day2_acute)
            db.session.commit()

            f2_acute_k = ExtractedField(
                document_id=self.doc_day2_acute.document_id,
                field_category="lab_test",
                field_name="potassium",
                field_label="Serum Potassium",
                extracted_value="6.8",  # +65.8% delta in 12h (Critical violation)
                unit="mmol/L",
                reference_range="3.5 - 5.1",
                confidence=0.98,
            )
            f2_acute_hosp = ExtractedField(
                document_id=self.doc_day2_acute.document_id,
                field_category="hospital",
                field_name="hospital_name",
                field_label="Hospital / Clinic Name",
                extracted_value="Metropolis Healthcare Diagnostics",
                confidence=0.99,
            )
            db.session.add_all([f2_acute_k, f2_acute_hosp])
            db.session.commit()

            self.admin_id = self.u_admin.user_id
            self.patient_id = self.u_patient.user_id
            self.doc1_id = self.doc_day1.document_id
            self.doc_norm_id = self.doc_day2_normal.document_id
            self.doc_acute_id = self.doc_day2_acute.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_get_or_create_facility(self):
        """Test facility provisioning and idempotent lookups."""
        with self.app.app_context():
            fac1 = get_or_create_facility("Thyrocare Technologies", city="Navi Mumbai", state="Maharashtra")
            self.assertIsNotNone(fac1.facility_id)
            self.assertEqual(fac1.name, "Thyrocare Technologies")
            self.assertEqual(fac1.accreditation_status, "NABL_ACCREDITED")
            self.assertEqual(fac1.quality_score, 95.0)

            # Idempotent lookup
            fac2 = get_or_create_facility("thyrocare technologies")
            self.assertEqual(fac1.facility_id, fac2.facility_id)

    def test_02_perform_delta_checks_normal_variation(self):
        """Test delta check on normal physiological shift within allowable limits."""
        with self.app.app_context():
            result = perform_delta_checks(self.doc_norm_id)
            self.assertTrue(result["has_historical_baseline"])
            self.assertEqual(result["violation_count"], 0)
            self.assertEqual(result["critical_violations"], 0)
            self.assertEqual(len(result["delta_checks"]), 1)
            check = result["delta_checks"][0]
            self.assertEqual(check["severity"], "normal")
            self.assertFalse(check["is_violation"])

    def test_03_perform_delta_checks_critical_violation(self):
        """Test acute delta shift exceeding critical threshold (e.g. Potassium +65% in 12h)."""
        with self.app.app_context():
            result = perform_delta_checks(self.doc_acute_id)
            self.assertTrue(result["has_historical_baseline"])
            self.assertEqual(result["violation_count"], 1)
            self.assertEqual(result["critical_violations"], 1)

            # Check DB record
            logs = LabDeltaCheckLog.query.filter_by(current_document_id=self.doc_acute_id).all()
            self.assertEqual(len(logs), 1)
            self.assertTrue(logs[0].is_delta_violation)
            self.assertEqual(logs[0].violation_severity, "critical")
            self.assertIn("Acute physiological shift", logs[0].clinical_note)

    def test_04_no_historical_baseline_handled_safely(self):
        """Test running delta check when no prior document exists for patient."""
        with self.app.app_context():
            result = perform_delta_checks(self.doc1_id)
            self.assertFalse(result["has_historical_baseline"])
            self.assertEqual(result["violation_count"], 0)
            self.assertEqual(len(result["delta_checks"]), 0)

    def test_05_update_lab_quality_metrics(self):
        """Test recomputing laboratory institutional quality and reliability score."""
        with self.app.app_context():
            fac = get_or_create_facility("Metropolis Healthcare Diagnostics")
            # Trigger delta check on acute doc to generate a violation record
            perform_delta_checks(self.doc_acute_id)

            metrics = update_lab_quality_metrics(fac.facility_id)
            self.assertEqual(metrics["facility_id"], fac.facility_id)
            self.assertGreater(metrics["total_reports"], 0)
            self.assertTrue(metrics["is_trusted"])
            self.assertLessEqual(metrics["quality_score"], 95.0)

    def test_06_lab_dashboard_and_detail_routes(self):
        """Test HTTP GET for /labs dashboard and /labs/<id> detail view."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["role"] = "admin"
            sess["username"] = "admin_pathologist"

        with self.app.app_context():
            fac = get_or_create_facility("SRL Diagnostics Pune")
            fac_id = fac.facility_id

        # Dashboard
        resp_dash = self.client.get("/labs")
        self.assertEqual(resp_dash.status_code, 200)
        self.assertIn(b"Laboratory Quality", resp_dash.data)
        self.assertIn(b"SRL Diagnostics Pune", resp_dash.data)

        # Detail
        resp_detail = self.client.get(f"/labs/{fac_id}")
        self.assertEqual(resp_detail.status_code, 200)
        self.assertIn(b"Reliability & Performance Metrics", resp_detail.data)

    def test_07_delta_check_api_and_trigger(self):
        """Test POST trigger and GET API endpoints for delta checks."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["role"] = "admin"
            sess["username"] = "admin_pathologist"

        # POST trigger
        resp_post = self.client.post(f"/labs/delta-check/{self.doc_acute_id}", follow_redirects=False)
        self.assertEqual(resp_post.status_code, 302)

        # Audit trail logged
        with self.app.app_context():
            trail = AuditTrailLog.query.filter_by(action_type="LAB_DELTA_CHECK").first()
            self.assertIsNotNone(trail)
            self.assertIn(f"Document #{self.doc_acute_id}", trail.details)

        # GET API
        resp_api = self.client.get(f"/labs/api/delta-check/{self.doc_acute_id}")
        self.assertEqual(resp_api.status_code, 200)
        json_data = resp_api.get_json()
        self.assertTrue(json_data["success"])
        self.assertEqual(json_data["data"]["violation_count"], 1)


if __name__ == "__main__":
    unittest.main()
