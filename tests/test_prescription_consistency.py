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
from models.document import MedicalDocument, ExtractedField, DuplicateRecord, PrescriptionConsistencyRecord

from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from routes.verification_routes import verify_bp
from routes.patient_routes import patient_bp
from routes.comparison_routes import compare_bp
from routes.consistency_routes import consistency_bp

from services.prescription_service import (
    check_prescription_consistency,
    extract_prescription_details,
    compute_string_similarity,
)


class PrescriptionConsistencyTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "rx-consistency-test-key-99"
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
        self.app.register_blueprint(consistency_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Users
            self.reviewer = User(
                username="dr_auditor",
                email="auditor@meditrust.org",
                role="reviewer",
                full_name="Dr. Clinical Auditor",
                is_active=True,
            )
            self.reviewer.set_password("ReviewerPass123#")

            self.patient_u1 = User(
                username="vikram_seth",
                email="vikram@example.com",
                role="patient",
                full_name="Vikram Seth",
                is_active=True,
            )
            self.patient_u1.set_password("PatientPass123#")

            self.patient_u2 = User(
                username="pooja_sharma",
                email="pooja@example.com",
                role="patient",
                full_name="Pooja Sharma",
                is_active=True,
            )
            self.patient_u2.set_password("PatientPass123#")

            db.session.add_all([self.reviewer, self.patient_u1, self.patient_u2])
            db.session.commit()

            # Seed Patients
            self.pat1 = Patient(
                user_id=self.patient_u1.user_id,
                global_pid="PID-VIKRAM-01",
                full_name="Vikram Seth",
                date_of_birth=date(1982, 3, 10),
                gender="Male",
            )
            self.pat2 = Patient(
                user_id=self.patient_u2.user_id,
                global_pid="PID-POOJA-02",
                full_name="Pooja Sharma",
                date_of_birth=date(1991, 7, 25),
                gender="Female",
            )
            db.session.add_all([self.pat1, self.pat2])
            db.session.commit()

            self.pat1_id = self.pat1.patient_id
            self.pat2_id = self.pat2.patient_id
            self.u1_id = self.patient_u1.user_id
            self.u2_id = self.patient_u2.user_id
            self.rev_id = self.reviewer.user_id

            # Seed Prescription Document for Vikram (issued Jan 10)
            self.rx_doc = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="prescription",
                original_filename="vikram_prescription_jan.pdf",
                stored_filename="rx_doc_01.pdf",
                file_path="test_uploads_tmp/rx_doc.pdf",
                file_size_bytes=35000,
                mime_type="application/pdf",
                sha256_hash="hash_rx_12345",
                verification_status="verified",
                upload_timestamp=datetime(2026, 1, 10, 10, 0),
            )
            db.session.add(self.rx_doc)
            db.session.commit()

            f_rx_p = ExtractedField(
                document_id=self.rx_doc.document_id,
                field_category="patient",
                field_name="patient_name",
                field_label="Patient Name",
                extracted_value="Vikram Seth",
            )
            f_rx_d = ExtractedField(
                document_id=self.rx_doc.document_id,
                field_category="doctor",
                field_name="doctor_name",
                field_label="Doctor Name",
                extracted_value="Dr. R. Kapoor",
            )
            f_rx_date = ExtractedField(
                document_id=self.rx_doc.document_id,
                field_category="date",
                field_name="prescription_date",
                field_label="Date",
                extracted_value="2026-01-10",
            )
            f_rx_med = ExtractedField(
                document_id=self.rx_doc.document_id,
                field_category="prescription",
                field_name="med_1",
                field_label="Medicine",
                extracted_value="Tab Metformin 500mg BD",
            )
            f_rx_test1 = ExtractedField(
                document_id=self.rx_doc.document_id,
                field_category="lab_test",
                field_name="ordered_test_1",
                field_label="Ordered Test",
                extracted_value="Fasting Blood Sugar",
            )
            f_rx_test2 = ExtractedField(
                document_id=self.rx_doc.document_id,
                field_category="lab_test",
                field_name="ordered_test_2",
                field_label="Ordered Test",
                extracted_value="HbA1c",
            )
            db.session.add_all([f_rx_p, f_rx_d, f_rx_date, f_rx_med, f_rx_test1, f_rx_test2])
            db.session.commit()

            # Seed Lab Report Document for Vikram (issued Jan 12, 2 days after prescription)
            self.lab_doc = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="lab_report",
                original_filename="vikram_lab_report_jan.pdf",
                stored_filename="lab_doc_01.pdf",
                file_path="test_uploads_tmp/lab_doc.pdf",
                file_size_bytes=52000,
                mime_type="application/pdf",
                sha256_hash="hash_lab_67890",
                verification_status="verified",
                upload_timestamp=datetime(2026, 1, 12, 11, 0),
            )
            db.session.add(self.lab_doc)
            db.session.commit()

            f_lab_p = ExtractedField(
                document_id=self.lab_doc.document_id,
                field_category="patient",
                field_name="patient_name",
                field_label="Patient Name",
                extracted_value="Vikram Seth",
            )
            f_lab_date = ExtractedField(
                document_id=self.lab_doc.document_id,
                field_category="date",
                field_name="report_date",
                field_label="Report Date",
                extracted_value="2026-01-12",
            )
            f_lab_t1 = ExtractedField(
                document_id=self.lab_doc.document_id,
                field_category="lab_test",
                field_name="fasting_glucose",
                field_label="Fasting Blood Sugar",
                extracted_value="98 mg/dL",
                unit="mg/dL",
                reference_range="70 - 100",
            )
            f_lab_t2 = ExtractedField(
                document_id=self.lab_doc.document_id,
                field_category="lab_test",
                field_name="hba1c",
                field_label="HbA1c (Glycated Hemoglobin)",
                extracted_value="5.6 %",
                unit="%",
                reference_range="< 5.7",
            )
            db.session.add_all([f_lab_p, f_lab_date, f_lab_t1, f_lab_t2])
            db.session.commit()

            self.rx_id = self.rx_doc.document_id
            self.lab_id = self.lab_doc.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -----------------------------------------------------------------
    # Test 1: Consistent Prescription and Lab Report Check
    # -----------------------------------------------------------------
    def test_01_consistent_prescription_and_lab_report(self):
        with self.app.app_context():
            res = check_prescription_consistency(self.rx_id, self.lab_id)
            self.assertIsNotNone(res["check_id"])
            self.assertEqual(res["reconciliation"]["patient_match_status"], "matched")
            self.assertEqual(res["reconciliation"]["patient_similarity_pct"], 100.0)
            self.assertEqual(res["reconciliation"]["timeline_status"], "valid")
            self.assertEqual(res["reconciliation"]["days_difference"], 2)

            # Ordered tests (FBS and HbA1c) were both completed
            self.assertIn("Fasting Blood Sugar", res["reconciliation"]["matched_tests"])
            self.assertIn("HbA1c (Glycated Hemoglobin)", res["reconciliation"]["matched_tests"])
            self.assertEqual(len(res["reconciliation"]["missing_tests"]), 0)

            # High consistency score
            self.assertGreaterEqual(res["consistency_score"], 85.0)
            self.assertEqual(res["consistency_status"], "consistent")

    # -----------------------------------------------------------------
    # Test 2: Patient Name Mismatch Detection
    # -----------------------------------------------------------------
    def test_02_patient_name_mismatch(self):
        with self.app.app_context():
            # Change patient name on lab report to someone else
            field_name = ExtractedField.query.filter_by(
                document_id=self.lab_id, field_name="patient_name"
            ).first()
            field_name.extracted_value = "Pooja Sharma"
            db.session.commit()

            res = check_prescription_consistency(self.rx_id, self.lab_id)
            self.assertEqual(res["reconciliation"]["patient_match_status"], "mismatched")
            self.assertLess(res["reconciliation"]["patient_similarity_pct"], 50.0)

            # Check finding code
            codes = [f["code"] for f in res["findings"]]
            self.assertIn("PATIENT_NAME_MISMATCH", codes)
            self.assertLess(res["consistency_score"], 65.0)

    # -----------------------------------------------------------------
    # Test 3: Inverted Timeline Anomaly
    # -----------------------------------------------------------------
    def test_03_inverted_timeline_anomaly(self):
        with self.app.app_context():
            # Lab report dated Jan 5, but prescription is Jan 10
            field_date = ExtractedField.query.filter_by(
                document_id=self.lab_id, field_name="report_date"
            ).first()
            field_date.extracted_value = "2026-01-05"
            db.session.commit()

            res = check_prescription_consistency(self.rx_id, self.lab_id)
            self.assertEqual(res["reconciliation"]["timeline_status"], "inverted")
            self.assertEqual(res["reconciliation"]["days_difference"], -5)

            codes = [f["code"] for f in res["findings"]]
            self.assertIn("INVERTED_TIMELINE", codes)
            self.assertLess(res["consistency_score"], 70.0)

    # -----------------------------------------------------------------
    # Test 4: Missing and Unprescribed Tests Reconciliation
    # -----------------------------------------------------------------
    def test_04_missing_and_unprescribed_tests(self):
        with self.app.app_context():
            # Add Lipid Profile to prescription (ordered, but won't be in lab report)
            extra_rx = ExtractedField(
                document_id=self.rx_id,
                field_category="lab_test",
                field_name="ordered_test_3",
                field_label="Ordered Test",
                extracted_value="Total Cholesterol",
            )
            # Add Creatinine to lab report (completed, but was not in prescription)
            extra_lab = ExtractedField(
                document_id=self.lab_id,
                field_category="lab_test",
                field_name="serum_creatinine",
                field_label="Serum Creatinine",
                extracted_value="0.9 mg/dL",
                unit="mg/dL",
            )
            db.session.add_all([extra_rx, extra_lab])
            db.session.commit()

            res = check_prescription_consistency(self.rx_id, self.lab_id)
            self.assertIn("Total Cholesterol", res["reconciliation"]["missing_tests"])
            self.assertIn("Serum Creatinine", res["reconciliation"]["unprescribed_tests"])

            codes = [f["code"] for f in res["findings"]]
            self.assertIn("MISSING_ORDERED_TESTS", codes)

    # -----------------------------------------------------------------
    # Test 5: Duplicate Prescription Re-use Detection
    # -----------------------------------------------------------------
    def test_05_duplicate_prescription_reuse(self):
        with self.app.app_context():
            # Create a duplicate record for rx_doc
            dup = DuplicateRecord(
                document_id=self.rx_id,
                matched_document_id=self.lab_id,
                match_type="exact_sha256",
                similarity_percentage=100.0,
            )
            db.session.add(dup)
            db.session.commit()

            res = check_prescription_consistency(self.rx_id, self.lab_id)
            self.assertTrue(res["reconciliation"]["is_duplicate_rx"])
            codes = [f["code"] for f in res["findings"]]
            self.assertIn("DUPLICATE_PRESCRIPTION", codes)

    # -----------------------------------------------------------------
    # Test 6: Route Execution & RBAC Authorization
    # -----------------------------------------------------------------
    def test_06_consistency_route_and_rbac(self):
        # 1. Unauthenticated -> 302 redirect
        res_unauth = self.client.get("/consistency")
        self.assertEqual(res_unauth.status_code, 302)

        # 2. Patient 1 accesses consistency page -> 200 OK
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "vikram_seth"
            sess["role"] = "patient"

        res_p1 = self.client.get("/consistency")
        self.assertEqual(res_p1.status_code, 200)

        # 3. Patient 1 runs check on their own documents -> 302 redirect to results
        post_data = {
            "rx_doc_id": self.rx_id,
            "clinical_doc_id": self.lab_id,
        }
        res_check = self.client.post("/consistency/check", data=post_data, follow_redirects=True)
        self.assertEqual(res_check.status_code, 200)
        self.assertIn(b"Prescription Reconciliation Result", res_check.data)

        # Verify audit log was recorded
        with self.app.app_context():
            audit = AuditTrailLog.query.filter_by(action_type="PRESCRIPTION_CONSISTENCY_CHECK").first()
            self.assertIsNotNone(audit)
            self.assertEqual(audit.user_id, self.u1_id)

    # -----------------------------------------------------------------
    # Test 7: API JSON Endpoint
    # -----------------------------------------------------------------
    def test_07_api_check_consistency(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u1_id
            sess["username"] = "vikram_seth"
            sess["role"] = "patient"

        res_api = self.client.get(f"/consistency/api/check/{self.rx_id}/{self.lab_id}")
        self.assertEqual(res_api.status_code, 200)
        data = res_api.get_json()
        self.assertIn("consistency_score", data)
        self.assertIn("reconciliation", data)

    def test_08_discharge_summary_medicine_and_diagnosis_consistency(self):
        """Tests Prescription vs Discharge Summary medicine name & diagnosis indication consistency."""
        with self.app.app_context():
            # Discharge summary mentioning Thyroid diagnosis + Levothyroxine medication,
            # which conflicts with Rx listing Tab Metformin 500mg BD
            ds_doc = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="discharge_summary",
                original_filename="discharge_summary.pdf",
                stored_filename="ds_01.pdf",
                file_path="test_uploads_tmp/ds_01.pdf",
                file_size_bytes=20000,
                mime_type="application/pdf",
                sha256_hash="ds_hash_999",
                extracted_text_raw="Diagnosis: Hypothyroidism\nDischarge Advice:\nTab. Levothyroxine 50mcg OD\n",
                upload_timestamp=datetime(2026, 1, 14, 12, 0),
            )
            db.session.add(ds_doc)
            db.session.commit()
            db.session.add_all([
                ExtractedField(document_id=ds_doc.document_id, field_category="patient", field_name="patient_name", field_label="Patient Name", extracted_value="Vikram Seth"),
                ExtractedField(document_id=ds_doc.document_id, field_category="diagnosis", field_name="diagnosis", field_label="Diagnosis", extracted_value="Hypothyroidism"),
                ExtractedField(document_id=ds_doc.document_id, field_category="prescription", field_name="med_ds", field_label="Medicine", extracted_value="Tab Levothyroxine 50mcg"),
            ])
            db.session.commit()

            res = check_prescription_consistency(self.rx_id, ds_doc.document_id)
            codes = {f["code"] for f in res["findings"]}
            self.assertIn("MEDICINE_CONSISTENCY_MISMATCH", codes)
            self.assertIn("DIAGNOSIS_MEDICATION_MISMATCH", codes)
            self.assertEqual(res["reconciliation"]["diagnosis_alignment_status"], "mismatched")

    def test_09_doctor_reg_future_date_duplicate_meds_and_authenticity(self):
        """Tests fallback medicine extraction, doctor reg extraction, future date, duplicate meds, and tampering authenticity."""
        from services.prescription_service import extract_prescription_details, check_prescription_authenticity

        with self.app.app_context():
            rx_bad = MedicalDocument(
                patient_id=self.pat1_id,
                uploader_id=self.u1_id,
                document_type="prescription",
                original_filename="bad_rx.pdf",
                stored_filename="bad_rx.pdf",
                file_path="test_uploads_tmp/bad_rx.pdf",
                file_size_bytes=12000,
                mime_type="application/pdf",
                sha256_hash="bad_rx_hash_123",
                tamper_risk_level="high",
                tamper_risk_score=75.0,
                extracted_text_raw=(
                    "Dr. Meera Nair | Reg No: MCI-44821\n"
                    "Rx:\n"
                    "Tab. Atorvastatin 10mg Nightly\n"
                    "Tab. Atorvastatin 20mg Morning\n"
                ),
            )
            db.session.add(rx_bad)
            db.session.commit()
            db.session.add_all([
                ExtractedField(document_id=rx_bad.document_id, field_category="date", field_name="report_date", field_label="Prescription Date", extracted_value="2099-12-31"),
                ExtractedField(document_id=rx_bad.document_id, field_category="prescription", field_name="m1", field_label="Medicine 1", extracted_value="Tab. Atorvastatin 10mg"),
                ExtractedField(document_id=rx_bad.document_id, field_category="prescription", field_name="m2", field_label="Medicine 2", extracted_value="Tab. Atorvastatin 20mg"),
            ])
            db.session.commit()

            details = extract_prescription_details(rx_bad)
            self.assertEqual(details["doctor_reg_no"], "MCI-44821")
            self.assertEqual(details["date_validation_status"], "future_dated")
            self.assertIn("atorvastatin", details["duplicate_medicines"])

            auth = check_prescription_authenticity(rx_bad, details)
            self.assertEqual(auth["status"], "suspicious")

            res = check_prescription_consistency(rx_bad.document_id, self.lab_id)
            codes = {f["code"] for f in res["findings"]}
            self.assertIn("FUTURE_PRESCRIPTION_DATE", codes)
            self.assertIn("DUPLICATE_MEDICINE_ON_RX", codes)
            self.assertIn("PRESCRIPTION_AUTHENTICITY_ALERT", codes)


if __name__ == "__main__":
    unittest.main()
