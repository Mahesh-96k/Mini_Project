import os
import sys
import unittest
from datetime import datetime, date

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask, session
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, ReportComparisonRecord
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from routes.verification_routes import verify_bp
from routes.patient_routes import patient_bp
from routes.comparison_routes import compare_bp
from services.comparison_service import compare_medical_reports, record_comparison_history


class ReportComparisonTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "report-compare-test-secret"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(dup_bp)
        self.app.register_blueprint(tamper_bp)
        self.app.register_blueprint(verify_bp)
        self.app.register_blueprint(patient_bp)
        self.app.register_blueprint(compare_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Users
            self.reviewer = User(
                username="dr_comparator",
                email="comparator@meditrust.org",
                role="reviewer",
                full_name="Dr. Comparison Lead",
                is_active=True,
            )
            self.reviewer.set_password("ReviewerPass123#")

            self.patient_u1 = User(
                username="patient_karan",
                email="karan@example.com",
                role="patient",
                full_name="Karan Malhotra",
                is_active=True,
            )
            self.patient_u1.set_password("PatientPass123#")

            self.patient_u2 = User(
                username="patient_sneha",
                email="sneha@example.com",
                role="patient",
                full_name="Sneha Rao",
                is_active=True,
            )
            self.patient_u2.set_password("PatientPass123#")

            db.session.add_all([self.reviewer, self.patient_u1, self.patient_u2])
            db.session.commit()

            # Seed Patients
            self.pat1 = Patient(
                user_id=self.patient_u1.user_id,
                global_pid="PID-KARAN-01",
                full_name="Karan Malhotra",
                date_of_birth=date(1988, 6, 20),
                gender="Male",
                blood_group="O+",
            )
            self.pat2 = Patient(
                user_id=self.patient_u2.user_id,
                global_pid="PID-SNEHA-02",
                full_name="Sneha Rao",
                date_of_birth=date(1992, 11, 5),
                gender="Female",
                blood_group="B+",
            )
            db.session.add_all([self.pat1, self.pat2])
            db.session.commit()

            self.pat1_id = self.pat1.patient_id
            self.pat2_id = self.pat2.patient_id
            self.u1_id = self.patient_u1.user_id
            self.u2_id = self.patient_u2.user_id
            self.rev_id = self.reviewer.user_id

            # Seed Doc A (Baseline Report) for Karan
            self.doc_a = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="lab_report",
                original_filename="karan_blood_panel_jan.pdf",
                stored_filename="doc_a_stored.pdf",
                file_path="test_uploads_tmp/doc_a.pdf",
                file_size_bytes=55000,
                mime_type="application/pdf",
                sha256_hash="hash_doc_a_1111",
                verification_status="verified",
                upload_timestamp=datetime(2026, 1, 15, 10, 0),
            )
            db.session.add(self.doc_a)
            db.session.commit()

            # Baseline biomarkers
            f_glu_a = ExtractedField(
                document_id=self.doc_a.document_id,
                field_category="lab_test",
                field_name="fasting_glucose",
                field_label="Fasting Blood Sugar",
                extracted_value="95 mg/dL",
                unit="mg/dL",
                reference_range="70 - 100",
                confidence=0.96,
            )
            f_hb_a = ExtractedField(
                document_id=self.doc_a.document_id,
                field_category="lab_test",
                field_name="hemoglobin",
                field_label="Hemoglobin (Hb)",
                extracted_value="14.0 g/dL",
                unit="g/dL",
                reference_range="13.0 - 17.0",
                confidence=0.98,
            )
            f_chol_a = ExtractedField(
                document_id=self.doc_a.document_id,
                field_category="lab_test",
                field_name="total_cholesterol",
                field_label="Total Cholesterol",
                extracted_value="190 mg/dL",
                unit="mg/dL",
                reference_range="125 - 200",
                confidence=0.95,
            )
            f_plt_a = ExtractedField(
                document_id=self.doc_a.document_id,
                field_category="lab_test",
                field_name="platelet_count",
                field_label="Platelet Count",
                extracted_value="250000 /mcL",
                unit="/mcL",
                reference_range="150000 - 450000",
                confidence=0.94,
            )
            f_creat_a = ExtractedField(
                document_id=self.doc_a.document_id,
                field_category="lab_test",
                field_name="serum_creatinine",
                field_label="Serum Creatinine",
                extracted_value="1.0 mg/dL",
                unit="mg/dL",
                reference_range="0.7 - 1.3",
                confidence=0.93,
            )
            db.session.add_all([f_glu_a, f_hb_a, f_chol_a, f_plt_a, f_creat_a])
            db.session.commit()

            # Seed Doc B (Follow-up Report) for Karan (2 months later)
            self.doc_b = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="lab_report",
                original_filename="karan_blood_panel_march.pdf",
                stored_filename="doc_b_stored.pdf",
                file_path="test_uploads_tmp/doc_b.pdf",
                file_size_bytes=57000,
                mime_type="application/pdf",
                sha256_hash="hash_doc_b_2222",
                verification_status="pending",
                upload_timestamp=datetime(2026, 3, 20, 11, 30),
            )
            db.session.add(self.doc_b)
            db.session.commit()

            # Follow-up biomarkers
            f_glu_b = ExtractedField(
                document_id=self.doc_b.document_id,
                field_category="lab_test",
                field_name="fasting_glucose",
                field_label="Fasting Blood Sugar",
                extracted_value="120 mg/dL",
                unit="mg/dL",
                reference_range="70 - 100",
                confidence=0.95,
            )
            f_hb_b = ExtractedField(
                document_id=self.doc_b.document_id,
                field_category="lab_test",
                field_name="hemoglobin",
                field_label="Hemoglobin (Hb)",
                extracted_value="13.5 g/dL",
                unit="g/dL",
                reference_range="11.5 - 15.0",  # Reference range shifted
                confidence=0.97,
            )
            f_chol_b = ExtractedField(
                document_id=self.doc_b.document_id,
                field_category="lab_test",
                field_name="total_cholesterol",
                field_label="Total Cholesterol",
                extracted_value="230 mg/dL",
                unit="mg/dL",
                reference_range="125 - 200",
                confidence=0.96,
            )
            f_plt_b = ExtractedField(
                document_id=self.doc_b.document_id,
                field_category="lab_test",
                field_name="platelet_count",
                field_label="Platelet Count",
                extracted_value="75000 /mcL",  # Critical drop (> 50%)
                unit="/mcL",
                reference_range="150000 - 450000",
                confidence=0.92,
            )
            f_hba1c_b = ExtractedField(
                document_id=self.doc_b.document_id,
                field_category="lab_test",
                field_name="hba1c",
                field_label="HbA1c (Glycated Hemoglobin)",
                extracted_value="6.8 %",
                unit="%",
                reference_range="< 5.7",
                confidence=0.95,
            )
            db.session.add_all([f_glu_b, f_hb_b, f_chol_b, f_plt_b, f_hba1c_b])
            db.session.commit()

            self.doc_a_id = self.doc_a.document_id
            self.doc_b_id = self.doc_b.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -----------------------------------------------------------------
    # Test 1: Compare Matched Biomarkers & Variances
    # -----------------------------------------------------------------
    def test_01_compare_matched_biomarkers(self):
        with self.app.app_context():
            res = compare_medical_reports(self.doc_a_id, self.doc_b_id)
            self.assertEqual(res["days_elapsed"], 64)
            self.assertEqual(res["summary"]["total_matched"], 4)  # Glucose, Hb, Cholesterol, Platelets

            matched = {t["test_name"]: t for t in res["matched_tests"]}

            # Fasting Glucose: 95 -> 120 (+25 mg/dL, +26.3%)
            glu = matched["Fasting Blood Sugar"]
            self.assertEqual(glu["base_numeric"], 95.0)
            self.assertEqual(glu["target_numeric"], 120.0)
            self.assertEqual(glu["abs_change"], 25.0)
            self.assertEqual(glu["pct_change"], 26.3)
            self.assertEqual(glu["trend"], "increased")

            # Hemoglobin: 14.0 -> 13.5 (-0.5 g/dL, -3.6%)
            hb = matched["Hemoglobin (Hb)"]
            self.assertEqual(hb["abs_change"], -0.5)
            self.assertEqual(hb["pct_change"], -3.6)
            self.assertEqual(hb["trend"], "decreased")

            # Cholesterol: 190 -> 230 (+40 mg/dL, +21.1%)
            chol = matched["Total Cholesterol"]
            self.assertEqual(chol["abs_change"], 40.0)
            self.assertEqual(chol["pct_change"], 21.1)
            self.assertEqual(chol["trend"], "increased")

    # -----------------------------------------------------------------
    # Test 2: Unit Mismatch Detection
    # -----------------------------------------------------------------
    def test_02_unit_mismatch_detection(self):
        with self.app.app_context():
            # Update doc_b's Glucose unit to mmol/L to test unit mismatch detection
            glu_field = ExtractedField.query.filter_by(
                document_id=self.doc_b_id, field_name="fasting_glucose"
            ).first()
            glu_field.unit = "mmol/L"
            db.session.commit()

            res = compare_medical_reports(self.doc_a_id, self.doc_b_id)
            self.assertGreater(res["summary"]["unit_mismatches_count"], 0)

            matched = {t["test_name"]: t for t in res["matched_tests"]}
            glu = matched["Fasting Blood Sugar"]
            self.assertTrue(glu["unit_mismatch"])

    # -----------------------------------------------------------------
    # Test 3: Reference Range Shift Detection
    # -----------------------------------------------------------------
    def test_03_reference_range_shift_detection(self):
        with self.app.app_context():
            res = compare_medical_reports(self.doc_a_id, self.doc_b_id)
            self.assertGreater(res["summary"]["range_mismatches_count"], 0)

            matched = {t["test_name"]: t for t in res["matched_tests"]}
            hb = matched["Hemoglobin (Hb)"]
            self.assertTrue(hb["range_mismatch"])
            self.assertEqual(hb["base_range"], "13.0 - 17.0")
            self.assertEqual(hb["target_range"], "11.5 - 15.0")

    # -----------------------------------------------------------------
    # Test 4: Abrupt Clinical Shift Alert (Severity = Critical)
    # -----------------------------------------------------------------
    def test_04_abrupt_clinical_shift_alert(self):
        with self.app.app_context():
            res = compare_medical_reports(self.doc_a_id, self.doc_b_id)
            matched = {t["test_name"]: t for t in res["matched_tests"]}

            # Platelets fell from 250,000 to 75,000 (-70%)
            plt = matched["Platelet Count"]
            self.assertEqual(plt["abs_change"], -175000.0)
            self.assertEqual(plt["pct_change"], -70.0)
            self.assertEqual(plt["severity"], "critical")

    # -----------------------------------------------------------------
    # Test 5: Unique Tests Partitioning (Base Only vs Target Only)
    # -----------------------------------------------------------------
    def test_05_unique_tests_partitioning(self):
        with self.app.app_context():
            res = compare_medical_reports(self.doc_a_id, self.doc_b_id)

            # Serum Creatinine was only in Doc A
            base_only_names = [t["test_name"] for t in res["base_only_tests"]]
            self.assertIn("Serum Creatinine", base_only_names)

            # HbA1c was only in Doc B
            target_only_names = [t["test_name"] for t in res["target_only_tests"]]
            self.assertIn("HbA1c (Glycated Hemoglobin)", target_only_names)

    # -----------------------------------------------------------------
    # Test 6: Route Execution & RBAC Authorization
    # -----------------------------------------------------------------
    def test_06_comparison_route_and_rbac(self):
        # 1. Unauthenticated -> 302 redirect to login
        res_unauth = self.client.get(f"/compare/{self.doc_a_id}/{self.doc_b_id}")
        self.assertEqual(res_unauth.status_code, 302)

        # 2. Patient 1 comparing Patient 1's reports -> 200 OK
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "patient_karan"
            sess["role"] = "patient"

        res_p1 = self.client.get(f"/compare/{self.doc_a_id}/{self.doc_b_id}")
        self.assertEqual(res_p1.status_code, 200)
        self.assertIn(b"Biomarker Comparison Matrix", res_p1.data)
        self.assertIn(b"Fasting Blood Sugar", res_p1.data)

        # Verify ReportComparisonRecord and AuditTrailLog were persisted
        with self.app.app_context():
            comp_rec = ReportComparisonRecord.query.filter_by(
                base_doc_id=self.doc_a_id, target_doc_id=self.doc_b_id
            ).first()
            self.assertIsNotNone(comp_rec)
            self.assertEqual(comp_rec.performed_by, self.u1_id)

            audit = AuditTrailLog.query.filter_by(action_type="REPORT_COMPARISON").first()
            self.assertIsNotNone(audit)
            self.assertEqual(audit.user_id, self.u1_id)

        # 3. Patient 2 attempting to compare Patient 1's reports -> 403 Forbidden
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u2_id
            sess["username"] = "patient_sneha"
            sess["role"] = "patient"

        res_forbidden = self.client.get(f"/compare/{self.doc_a_id}/{self.doc_b_id}")
        self.assertEqual(res_forbidden.status_code, 403)

        # 4. Reviewer comparing Patient 1's reports -> 200 OK
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["username"] = "dr_comparator"
            sess["role"] = "reviewer"

        res_reviewer = self.client.get(f"/compare/{self.doc_a_id}/{self.doc_b_id}")
        self.assertEqual(res_reviewer.status_code, 200)

    # -----------------------------------------------------------------
    # Test 7: API JSON Differential Endpoint
    # -----------------------------------------------------------------
    def test_07_api_report_diff(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "patient_karan"
            sess["role"] = "patient"

        res_api = self.client.get(f"/compare/api/{self.doc_a_id}/{self.doc_b_id}")
        self.assertEqual(res_api.status_code, 200)
        data = res_api.get_json()
        self.assertIn("matched_tests", data)
        self.assertEqual(data["summary"]["total_matched"], 4)


if __name__ == "__main__":
    unittest.main()
