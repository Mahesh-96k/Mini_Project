import os
import sys
import unittest
from datetime import datetime, date

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.notification import Notification
from models.biomarker_trends import BiomarkerTrajectoryAlert
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.patient_routes import patient_bp
from routes.comparison_routes import compare_bp
from routes.trend_routes import trend_bp
from routes.test_analysis_routes import test_analysis_bp
from services.test_analysis_service import (
    analyze_document_blood_tests,
    canonicalize_blood_test_name,
    check_unit_consistency,
    NON_FRAUD_CLINICAL_DISCLAIMER,
)
from services.trend_analysis_service import format_chartjs_series


class MedicalTestAnalysisTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "test-med-test-analysis-secret"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)
        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(patient_bp)
        self.app.register_blueprint(compare_bp)
        self.app.register_blueprint(trend_bp)
        self.app.register_blueprint(test_analysis_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            self.doctor = User(
                username="dr_clinical",
                email="dr@meditrust.test",
                role="doctor",
                full_name="Dr. Clinical Reviewer",
                is_active=True,
            )
            self.doctor.set_password("DoctorPass123!")

            self.pat_female_u = User(
                username="pat_female",
                email="female@meditrust.test",
                role="patient",
                full_name="Anita Female",
                is_active=True,
            )
            self.pat_female_u.set_password("PatientPass123!")

            self.pat_male_u = User(
                username="pat_male",
                email="male@meditrust.test",
                role="patient",
                full_name="Raj Male",
                is_active=True,
            )
            self.pat_male_u.set_password("PatientPass123!")

            self.pat_ped_u = User(
                username="pat_ped",
                email="ped@meditrust.test",
                role="patient",
                full_name="Aarav Child",
                is_active=True,
            )
            self.pat_ped_u.set_password("PatientPass123!")

            db.session.add_all([self.doctor, self.pat_female_u, self.pat_male_u, self.pat_ped_u])
            db.session.commit()

            self.pat_female = Patient(
                user_id=self.pat_female_u.user_id,
                global_pid="MT-P-FEM-1",
                full_name="Anita Female",
                date_of_birth=date(1992, 5, 10),
                gender="Female",
            )
            self.pat_male = Patient(
                user_id=self.pat_male_u.user_id,
                global_pid="MT-P-MAL-2",
                full_name="Raj Male",
                date_of_birth=date(1988, 3, 20),
                gender="Male",
            )
            self.pat_ped = Patient(
                user_id=self.pat_ped_u.user_id,
                global_pid="MT-P-PED-3",
                full_name="Aarav Child",
                date_of_birth=date(2019, 6, 1),
                gender="Male",
            )
            db.session.add_all([self.pat_female, self.pat_male, self.pat_ped])
            db.session.commit()

            self.doctor_id = self.doctor.user_id
            self.fem_uid = self.pat_female_u.user_id
            self.male_uid = self.pat_male_u.user_id
            self.fem_pid = self.pat_female.patient_id
            self.male_pid = self.pat_male.patient_id
            self.ped_pid = self.pat_ped.patient_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_core_blood_panel_comparison_unit_and_non_fraud_flags(self):
        """Tests all 6 blood panel markers, unit consistency, non-fraud clinical flagging, and prev/current comparison."""
        self.assertEqual(canonicalize_blood_test_name("Haemoglobin"), "Hemoglobin")
        self.assertEqual(canonicalize_blood_test_name("Fasting Blood Sugar"), "Blood Glucose (Fasting)")
        self.assertEqual(canonicalize_blood_test_name("Total Cholesterol"), "Total Cholesterol")
        self.assertEqual(canonicalize_blood_test_name("RBC Count"), "RBC Count")
        self.assertEqual(canonicalize_blood_test_name("WBC"), "WBC Count")
        self.assertEqual(canonicalize_blood_test_name("Platelet Count"), "Platelet Count")

        bad_unit = check_unit_consistency("Hemoglobin", "mg/kg")
        self.assertFalse(bad_unit["is_consistent"])

        with self.app.app_context():
            doc_prev = MedicalDocument(
                patient_id=self.male_pid,
                uploader_id=self.male_uid,
                document_type="lab_report",
                original_filename="cbc_prev.pdf",
                stored_filename="cbc_prev.pdf",
                file_path="/tmp/cbc_prev.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="1" * 64,
                upload_timestamp=datetime(2026, 10, 1, 9, 0, 0),
            )
            doc_curr = MedicalDocument(
                patient_id=self.male_pid,
                uploader_id=self.male_uid,
                document_type="lab_report",
                original_filename="cbc_curr.pdf",
                stored_filename="cbc_curr.pdf",
                file_path="/tmp/cbc_curr.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="2" * 64,
                upload_timestamp=datetime(2026, 11, 1, 9, 0, 0),
            )
            db.session.add_all([doc_prev, doc_curr])
            db.session.commit()

            # Previous baseline values
            db.session.add_all([
                ExtractedField(document_id=doc_prev.document_id, field_category="lab_test", field_name="hemoglobin", field_label="Haemoglobin", extracted_value="14.5", unit="g/dL", reference_range="13.5 - 17.5"),
                ExtractedField(document_id=doc_prev.document_id, field_category="lab_test", field_name="glucose", field_label="Fasting Blood Sugar", extracted_value="95", unit="mg/dL", reference_range="70 - 99"),
                ExtractedField(document_id=doc_prev.document_id, field_category="lab_test", field_name="cholesterol", field_label="Total Cholesterol", extracted_value="180", unit="mg/dL", reference_range="< 200"),
                ExtractedField(document_id=doc_prev.document_id, field_category="lab_test", field_name="rbc", field_label="RBC Count", extracted_value="4.8", unit="million/mcL", reference_range="4.5 - 5.9"),
                ExtractedField(document_id=doc_prev.document_id, field_category="lab_test", field_name="wbc", field_label="WBC Count", extracted_value="6500", unit="/mcL", reference_range="4000 - 11000"),
                ExtractedField(document_id=doc_prev.document_id, field_category="lab_test", field_name="platelets", field_label="Platelet Count", extracted_value="240000", unit="/mcL", reference_range="150000 - 450000"),
            ])
            # Current follow-up with unusual Glucose (185 High), unit mismatch on RBC, elevated Cholesterol (245)
            db.session.add_all([
                ExtractedField(document_id=doc_curr.document_id, field_category="lab_test", field_name="hemoglobin", field_label="Haemoglobin", extracted_value="14.1", unit="g/dL", reference_range="13.5 - 17.5"),
                ExtractedField(document_id=doc_curr.document_id, field_category="lab_test", field_name="glucose", field_label="Fasting Blood Sugar", extracted_value="185", unit="mg/dL", reference_range="70 - 99"),
                ExtractedField(document_id=doc_curr.document_id, field_category="lab_test", field_name="cholesterol", field_label="Total Cholesterol", extracted_value="245", unit="mg/dL", reference_range="< 200"),
                ExtractedField(document_id=doc_curr.document_id, field_category="lab_test", field_name="rbc", field_label="RBC Count", extracted_value="4.7", unit="kg/L", reference_range="4.5 - 5.9"),
                ExtractedField(document_id=doc_curr.document_id, field_category="lab_test", field_name="wbc", field_label="WBC Count", extracted_value="7200", unit="/mcL", reference_range="4000 - 11000"),
                ExtractedField(document_id=doc_curr.document_id, field_category="lab_test", field_name="platelets", field_label="Platelet Count", extracted_value="235000", unit="/mcL", reference_range="150000 - 450000"),
            ])
            db.session.commit()

            res = analyze_document_blood_tests(doc_curr.document_id)
            self.assertEqual(res["previous_document_id"], doc_prev.document_id)
            self.assertEqual(len(res["analyzed_tests"]), 6)
            self.assertEqual(len(res["unit_issues"]), 1)
            self.assertEqual(res["non_fraud_disclaimer"], NON_FRAUD_CLINICAL_DISCLAIMER)

            # Verify every unusual finding is strictly marked is_fraud_proof=False
            self.assertGreaterEqual(len(res["unusual_flags"]), 3)
            for uf in res["unusual_flags"]:
                self.assertFalse(uf["is_fraud_proof"])
                self.assertIn(uf["flag_category"], ("clinical_alert", "data_quality_flag", "critical_panic_alert"))

            # Verify prev vs curr comparison covers all 6 core tests
            comp_names = {c["test_name"] for c in res["panel_comparison"]}
            for required in ("Hemoglobin", "Blood Glucose (Fasting)", "Total Cholesterol", "RBC Count", "WBC Count", "Platelet Count"):
                self.assertIn(required, comp_names)

            # Verify Chart.js trend series returns Cholesterol & RBC reference ranges too
            chol_series = format_chartjs_series(self.male_pid, "Total Cholesterol")
            self.assertEqual(chol_series["count"], 2)
            self.assertEqual(chol_series["ref_high"], 199.0)

    def test_02_age_and_sex_validated_reference_ranges(self):
        """Tests male, female, pediatric, and fallback reference interval adjustments."""
        with self.app.app_context():
            # Hb 12.8 g/dL: Normal for Adult Female (12.0-15.5) and Pediatric (11.5-14.5), Low for Adult Male (13.5-17.5)!
            doc_fem = MedicalDocument(
                patient_id=self.fem_pid, uploader_id=self.fem_uid, document_type="lab_report",
                original_filename="fem_hb.pdf", stored_filename="fem_hb.pdf", file_path="/tmp/fem_hb.pdf",
                file_size_bytes=500, mime_type="application/pdf", sha256_hash="a" * 64,
            )
            doc_mal = MedicalDocument(
                patient_id=self.male_pid, uploader_id=self.male_uid, document_type="lab_report",
                original_filename="mal_hb.pdf", stored_filename="mal_hb.pdf", file_path="/tmp/mal_hb.pdf",
                file_size_bytes=500, mime_type="application/pdf", sha256_hash="b" * 64,
            )
            doc_ped = MedicalDocument(
                patient_id=self.ped_pid, uploader_id=self.doctor_id, document_type="lab_report",
                original_filename="ped_wbc.pdf", stored_filename="ped_wbc.pdf", file_path="/tmp/ped_wbc.pdf",
                file_size_bytes=500, mime_type="application/pdf", sha256_hash="c" * 64,
            )
            db.session.add_all([doc_fem, doc_mal, doc_ped])
            db.session.commit()

            db.session.add_all([
                ExtractedField(document_id=doc_fem.document_id, field_category="lab_test", field_name="hb", field_label="Hemoglobin", extracted_value="12.8", unit="g/dL"),
                ExtractedField(document_id=doc_mal.document_id, field_category="lab_test", field_name="hb", field_label="Hemoglobin", extracted_value="12.8", unit="g/dL"),
                ExtractedField(document_id=doc_ped.document_id, field_category="lab_test", field_name="wbc", field_label="WBC Count", extracted_value="12500", unit="/mcL"),
            ])
            db.session.commit()

            res_fem = analyze_document_blood_tests(doc_fem.document_id)
            res_mal = analyze_document_blood_tests(doc_mal.document_id)
            res_ped = analyze_document_blood_tests(doc_ped.document_id)

            self.assertEqual(res_fem["demographics"]["cohort"], "adult_female")
            self.assertEqual(res_fem["analyzed_tests"][0]["status"], "Normal")

            self.assertEqual(res_mal["demographics"]["cohort"], "adult_male")
            self.assertEqual(res_mal["analyzed_tests"][0]["status"], "Low")

            # Pediatric WBC 12,500 is Normal in Pediatric range (5,000 - 14,000), unlike adult max 11,000!
            self.assertEqual(res_ped["demographics"]["cohort"], "pediatric")
            self.assertEqual(res_ped["analyzed_tests"][0]["status"], "Normal")

    def test_03_critical_lab_notifications_and_routes(self):
        """Tests critical panic threshold detection, Notification dispatch, and RBAC HTTP endpoints."""
        with self.app.app_context():
            doc_crit = MedicalDocument(
                patient_id=self.fem_pid,
                uploader_id=self.fem_uid,
                document_type="lab_report",
                original_filename="panic_report.pdf",
                stored_filename="panic_report.pdf",
                file_path="/tmp/panic_report.pdf",
                file_size_bytes=500,
                mime_type="application/pdf",
                sha256_hash="d" * 64,
            )
            db.session.add(doc_crit)
            db.session.commit()

            # Critical Hemoglobin 5.8 g/dL & Critical Platelets 28,000 /mcL
            db.session.add_all([
                ExtractedField(document_id=doc_crit.document_id, field_category="lab_test", field_name="hb", field_label="Haemoglobin", extracted_value="5.8", unit="g/dL", reference_range="12.0 - 15.5"),
                ExtractedField(document_id=doc_crit.document_id, field_category="lab_test", field_name="plt", field_label="Platelet Count", extracted_value="28000", unit="/mcL", reference_range="150000 - 450000"),
            ])
            db.session.commit()

            res = analyze_document_blood_tests(doc_crit.document_id, notify_critical=True)
            self.assertEqual(len(res["critical_alerts"]), 2)
            self.assertGreaterEqual(res["notifications_sent"], 2)  # Patient + doctor

            # Idempotency check: re-running does not spam duplicate notifications
            res_again = analyze_document_blood_tests(doc_crit.document_id, notify_critical=True)
            self.assertEqual(res_again["notifications_sent"], 0)

            notifs = Notification.query.filter_by(category="critical_lab_result").all()
            self.assertGreaterEqual(len(notifs), 2)
            doc_id = doc_crit.document_id

        # Patient access & RBAC
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.male_uid
            sess["role"] = "patient"
            sess["username"] = "pat_male"
        self.assertEqual(self.client.get(f"/test-analysis/{doc_id}").status_code, 403)

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.fem_uid
            sess["role"] = "patient"
            sess["username"] = "pat_female"

        resp_html = self.client.get(f"/test-analysis/{doc_id}")
        self.assertEqual(resp_html.status_code, 200)
        self.assertIn(b"Critical Laboratory Result Alert", resp_html.data)
        self.assertIn(b"NOT treated as automatic evidence of fraud", resp_html.data)

        resp_api = self.client.get(f"/test-analysis/api/{doc_id}")
        self.assertEqual(resp_api.status_code, 200)
        self.assertTrue(resp_api.get_json()["success"])

        resp_notif = self.client.get("/test-analysis/api/critical-notifications")
        self.assertEqual(resp_notif.status_code, 200)
        self.assertGreaterEqual(resp_notif.get_json()["count"], 1)


if __name__ == "__main__":
    unittest.main()
