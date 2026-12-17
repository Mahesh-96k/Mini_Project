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
from models.document import MedicalDocument, ExtractedField, BillingAuditRecord

from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from routes.verification_routes import verify_bp
from routes.patient_routes import patient_bp
from routes.comparison_routes import compare_bp
from routes.consistency_routes import consistency_bp
from routes.billing_routes import billing_bp

from services.billing_service import audit_medical_bill, extract_billing_line_items


class BillingDiscrepancyTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "billing-audit-test-key-99"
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
        self.app.register_blueprint(billing_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Create test patient user and reviewer
            self.u_patient = User(
                username="anita_patient",
                email="anita@test.com",
                full_name="Anita Deshmukh",
                role="patient",
                is_active=True,
            )
            self.u_patient.set_password("SecurePass123!")

            self.u_reviewer = User(
                username="dr_reviewer",
                email="reviewer@test.com",
                full_name="Dr. Reviewer",
                role="reviewer",
                is_active=True,
            )
            self.u_reviewer.set_password("SecurePass123!")

            self.u_other_patient = User(
                username="other_patient",
                email="other@test.com",
                full_name="Other Patient",
                role="patient",
                is_active=True,
            )
            self.u_other_patient.set_password("SecurePass123!")

            db.session.add_all([self.u_patient, self.u_reviewer, self.u_other_patient])
            db.session.commit()

            self.pat_id = self.u_patient.user_id
            self.rev_id = self.u_reviewer.user_id
            self.other_pat_id = self.u_other_patient.user_id

            # Create patient clinical record
            self.patient = Patient(
                user_id=self.pat_id,
                global_pid="PAT-MED-9901",
                full_name="Anita Deshmukh",
                date_of_birth=date(1990, 8, 20),
                gender="Female",
                blood_group="B+",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_record_id = self.patient.patient_id

            # Seed a clean medical bill
            self.clean_bill_doc = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="bill",
                original_filename="hospital_invoice_jan.pdf",
                stored_filename="inv_01.pdf",
                file_path="test_uploads_tmp/inv_01.pdf",
                file_size_bytes=35000,
                mime_type="application/pdf",
                sha256_hash="hash_bill_111",
                verification_status="verified",
                upload_timestamp=datetime(2026, 1, 15, 10, 0),
            )
            db.session.add(self.clean_bill_doc)
            db.session.commit()
            self.clean_bill_id = self.clean_bill_doc.document_id

            # Clean bill fields: Grand total = 1000 (Consultation 500, Metformin 200, Fasting Glucose 300)
            f_b_tot = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_total",
                field_name="grand_total",
                field_label="Total Billed Amount",
                extracted_value="1000.00",
            )
            f_b_item1 = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_1",
                field_label="Physician Specialist Consultation",
                extracted_value="500.00",
            )
            f_b_item2 = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_2",
                field_label="Tab Metformin 500mg",
                extracted_value="200.00",
            )
            f_b_item3 = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_3",
                field_label="Fasting Blood Sugar Test",
                extracted_value="300.00",
            )
            db.session.add_all([f_b_tot, f_b_item1, f_b_item2, f_b_item3])

            # Seed matching prescription
            self.rx_doc = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="prescription",
                original_filename="dr_rx_jan.pdf",
                stored_filename="rx_01.pdf",
                file_path="test_uploads_tmp/rx_01.pdf",
                file_size_bytes=32000,
                mime_type="application/pdf",
                sha256_hash="hash_rx_111",
                verification_status="verified",
                upload_timestamp=datetime(2026, 1, 14, 11, 0),
            )
            db.session.add(self.rx_doc)
            db.session.commit()
            self.rx_id = self.rx_doc.document_id

            f_rx_med = ExtractedField(
                document_id=self.rx_id,
                field_category="prescription",
                field_name="med_1",
                field_label="Medicine",
                extracted_value="Tab Metformin 500mg BD",
            )
            f_rx_test = ExtractedField(
                document_id=self.rx_id,
                field_category="lab_test",
                field_name="test_1",
                field_label="Ordered Test",
                extracted_value="Fasting Blood Sugar",
            )
            db.session.add_all([f_rx_med, f_rx_test])

            # Seed matching lab report
            self.lab_doc = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="lab_report",
                original_filename="lab_report_jan.pdf",
                stored_filename="lab_01.pdf",
                file_path="test_uploads_tmp/lab_01.pdf",
                file_size_bytes=42000,
                mime_type="application/pdf",
                sha256_hash="hash_lab_111",
                verification_status="verified",
                upload_timestamp=datetime(2026, 1, 15, 9, 0),
            )
            db.session.add(self.lab_doc)
            db.session.commit()
            self.lab_id = self.lab_doc.document_id

            f_lab_t1 = ExtractedField(
                document_id=self.lab_id,
                field_category="lab_test",
                field_name="fasting_glucose",
                field_label="Fasting Blood Sugar",
                extracted_value="94 mg/dL",
                unit="mg/dL",
            )
            db.session.add(f_lab_t1)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -----------------------------------------------------------------
    # Test 1: Clean Bill Reconciliation Check
    # -----------------------------------------------------------------
    def test_01_clean_bill_reconciliation(self):
        with self.app.app_context():
            res = audit_medical_bill(
                bill_doc_id=self.clean_bill_id,
                prescription_doc_id=self.rx_id,
                lab_doc_id=self.lab_id,
            )
            self.assertIsNotNone(res["audit_id"])
            self.assertEqual(res["total_billed_amount"], 1000.0)
            self.assertEqual(res["calculated_sum_amount"], 1000.0)
            self.assertTrue(res["math_valid"])
            self.assertEqual(res["math_discrepancy_amount"], 0.0)
            self.assertEqual(len(res["duplicate_items"]), 0)
            self.assertEqual(len(res["unprescribed_items"]), 0)
            self.assertEqual(len(res["unperformed_tests"]), 0)
            self.assertEqual(len(res["unbundled_items"]), 0)
            self.assertGreaterEqual(res["discrepancy_score"], 85.0)
            self.assertEqual(res["audit_status"], "clean")
            self.assertEqual(len(res["findings"]), 0)

    # -----------------------------------------------------------------
    # Test 2: Mathematical Sum Mismatch Detection
    # -----------------------------------------------------------------
    def test_02_math_sum_mismatch(self):
        with self.app.app_context():
            # Modify the bill's grand total to 1800 (items sum to 1000)
            tot_field = ExtractedField.query.filter_by(
                document_id=self.clean_bill_id, field_name="grand_total"
            ).first()
            tot_field.extracted_value = "1800.00"
            db.session.commit()

            res = audit_medical_bill(bill_doc_id=self.clean_bill_id)
            self.assertFalse(res["math_valid"])
            self.assertEqual(res["math_discrepancy_amount"], 800.0)
            codes = [f["code"] for f in res["findings"]]
            self.assertIn("MATH_SUM_MISMATCH", codes)
            self.assertLess(res["discrepancy_score"], 85.0)

    # -----------------------------------------------------------------
    # Test 3: Duplicate Line Item Billing Detection
    # -----------------------------------------------------------------
    def test_03_duplicate_line_items_detection(self):
        with self.app.app_context():
            # Add a redundant second consultation fee
            dup_item = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_4",
                field_label="Physician Specialist Consultation",
                extracted_value="500.00",
            )
            # Update grand total to 1500 to keep math aligned
            tot_field = ExtractedField.query.filter_by(
                document_id=self.clean_bill_id, field_name="grand_total"
            ).first()
            tot_field.extracted_value = "1500.00"
            db.session.add(dup_item)
            db.session.commit()

            res = audit_medical_bill(bill_doc_id=self.clean_bill_id)
            self.assertEqual(len(res["duplicate_items"]), 1)
            codes = [f["code"] for f in res["findings"]]
            self.assertIn("DUPLICATE_LINE_ITEMS", codes)

    # -----------------------------------------------------------------
    # Test 4: Phantom Lab Tests (Billed but Unperformed) Detection
    # -----------------------------------------------------------------
    def test_04_phantom_lab_tests_unperformed(self):
        with self.app.app_context():
            # Add an unperformed diagnostic test on the bill (e.g. Thyroid Profile)
            phantom_item = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_4",
                field_label="Thyroid Profile (TSH, T3, T4)",
                extracted_value="650.00",
            )
            tot_field = ExtractedField.query.filter_by(
                document_id=self.clean_bill_id, field_name="grand_total"
            ).first()
            tot_field.extracted_value = "1650.00"
            db.session.add(phantom_item)
            db.session.commit()

            # Audit against lab report (which only performed Fasting Blood Sugar)
            res = audit_medical_bill(
                bill_doc_id=self.clean_bill_id,
                lab_doc_id=self.lab_id,
            )
            self.assertEqual(len(res["unperformed_tests"]), 1)
            codes = [f["code"] for f in res["findings"]]
            self.assertIn("UNPERFORMED_TESTS_BILLED", codes)

    # -----------------------------------------------------------------
    # Test 5: Unprescribed Medications Billed Detection
    # -----------------------------------------------------------------
    def test_05_unprescribed_medications_billed(self):
        with self.app.app_context():
            # Add an unprescribed medication on the bill
            unprescribed_med = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_5",
                field_label="Tab Rosuvastatin 20mg",
                extracted_value="450.00",
            )
            tot_field = ExtractedField.query.filter_by(
                document_id=self.clean_bill_id, field_name="grand_total"
            ).first()
            tot_field.extracted_value = "1450.00"
            db.session.add(unprescribed_med)
            db.session.commit()

            res = audit_medical_bill(
                bill_doc_id=self.clean_bill_id,
                prescription_doc_id=self.rx_id,
            )
            self.assertEqual(len(res["unprescribed_items"]), 1)
            codes = [f["code"] for f in res["findings"]]
            self.assertIn("UNPRESCRIBED_MEDICATIONS_BILLED", codes)

    # -----------------------------------------------------------------
    # Test 6: Unbundled Package Charges Detection
    # -----------------------------------------------------------------
    def test_06_unbundled_charges_detection(self):
        with self.app.app_context():
            # Add Lipid Profile package AND individual component (Total Cholesterol)
            package_item = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_pkg",
                field_label="Comprehensive Lipid Profile Package",
                extracted_value="800.00",
            )
            unbundled_comp = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_comp",
                field_label="Serum Total Cholesterol",
                extracted_value="250.00",
            )
            tot_field = ExtractedField.query.filter_by(
                document_id=self.clean_bill_id, field_name="grand_total"
            ).first()
            tot_field.extracted_value = "2050.00"
            db.session.add_all([package_item, unbundled_comp])
            db.session.commit()

            res = audit_medical_bill(bill_doc_id=self.clean_bill_id)
            self.assertGreaterEqual(len(res["unbundled_items"]), 1)
            codes = [f["code"] for f in res["findings"]]
            self.assertIn("UNBUNDLED_CHARGES_DETECTED", codes)

    # -----------------------------------------------------------------
    # Test 7: RBAC Access Control & JSON API Verification
    # -----------------------------------------------------------------
    def test_07_rbac_and_json_api(self):
        # 1. Patient viewing own bill audit
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_id
            sess["role"] = "patient"

        resp = self.client.get(f"/billing/audit/{self.clean_bill_id}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Forensic Billing Audit", resp.data)

        # 2. Other patient viewing someone else's bill -> 403 Forbidden
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.other_pat_id
            sess["role"] = "patient"

        resp_forbidden = self.client.get(f"/billing/audit/{self.clean_bill_id}")
        self.assertEqual(resp_forbidden.status_code, 403)

        # 3. Reviewer role has full access
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["role"] = "reviewer"

        resp_rev = self.client.get(f"/billing/audit/{self.clean_bill_id}")
        self.assertEqual(resp_rev.status_code, 200)

        # 4. JSON REST API endpoint
        resp_api = self.client.get(f"/billing/api/audit/{self.clean_bill_id}")
        self.assertEqual(resp_api.status_code, 200)
        api_data = resp_api.get_json()
        self.assertTrue(api_data["success"])
        self.assertEqual(api_data["audit"]["bill_doc_id"], self.clean_bill_id)

    def test_08_consultation_procedure_overcharges_and_patterns(self):
        """Tests OCR line-item extraction, consultation fee analysis, procedure tariff comparison, and unusual billing patterns."""
        with self.app.app_context():
            bill_ocr = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="bill",
                original_filename="apollo_overcharge_bill.pdf",
                stored_filename="apollo_overcharge_bill.pdf",
                file_path="test_uploads_tmp/apollo_overcharge_bill.pdf",
                file_size_bytes=45000,
                mime_type="application/pdf",
                sha256_hash="hash_bill_overcharge_888",
                extracted_text_raw=(
                    "Specialist Consultation Fee Rs. 4500.00\n"
                    "Wound Dressing Procedure Rs. 3500.00\n"
                    "ECG Test Rs. 500.00\n"
                    "Miscellaneous Consumables Charges Rs. 5000.00\n"
                    "Grand Total 13500.00\n"
                ),
            )
            db.session.add(bill_ocr)
            db.session.commit()

            res = audit_medical_bill(bill_doc_id=bill_ocr.document_id)
            codes = {f["code"] for f in res["findings"]}
            self.assertIn("CONSULTATION_FEE_OVERCHARGE", codes)
            self.assertIn("PROCEDURE_CHARGE_OVERCHARGE", codes)
            self.assertIn("UNUSUAL_BILLING_PATTERN", codes)
            self.assertEqual(res["consultation_analysis"]["status"], "Flagged")
            self.assertTrue(any(pc["flagged"] for pc in res["procedure_comparison"]))
            self.assertGreaterEqual(len(res["unusual_patterns"]), 1)

    def test_09_repeated_charges_and_cross_bill_duplicate(self):
        """Tests fuzzy repeated service charges and cross-bill duplicate invoice detection."""
        with self.app.app_context():
            # Fuzzy repeated charge on clean bill ("Physician Consultation" vs "Physician Specialist Consultation")
            rep_field = ExtractedField(
                document_id=self.clean_bill_id,
                field_category="billing_item",
                field_name="item_rep",
                field_label="Physician Specialist Consultation Fee",
                extracted_value="500.00",
            )
            tot_field = ExtractedField.query.filter_by(document_id=self.clean_bill_id, field_name="grand_total").first()
            tot_field.extracted_value = "1500.00"
            db.session.add(rep_field)
            db.session.commit()

            # Second identical bill uploaded for same patient -> cross-bill duplicate
            dup_bill = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="bill",
                original_filename="hospital_invoice_copy.pdf",
                stored_filename="inv_copy.pdf",
                file_path="test_uploads_tmp/inv_copy.pdf",
                file_size_bytes=35000,
                mime_type="application/pdf",
                sha256_hash="hash_bill_copy_222",
            )
            db.session.add(dup_bill)
            db.session.commit()
            db.session.add_all([
                ExtractedField(document_id=dup_bill.document_id, field_category="billing_total", field_name="grand_total", field_label="Total Billed Amount", extracted_value="1500.00"),
                ExtractedField(document_id=dup_bill.document_id, field_category="billing_item", field_name="i1", field_label="Physician Specialist Consultation", extracted_value="500.00"),
                ExtractedField(document_id=dup_bill.document_id, field_category="billing_item", field_name="i2", field_label="Tab Metformin 500mg", extracted_value="200.00"),
                ExtractedField(document_id=dup_bill.document_id, field_category="billing_item", field_name="i3", field_label="Fasting Blood Sugar Test", extracted_value="300.00"),
                ExtractedField(document_id=dup_bill.document_id, field_category="billing_item", field_name="i4", field_label="Physician Specialist Consultation Fee", extracted_value="500.00"),
            ])
            db.session.commit()

            res = audit_medical_bill(bill_doc_id=dup_bill.document_id)
            codes = {f["code"] for f in res["findings"]}
            self.assertIn("REPEATED_SERVICE_CHARGES", codes)
            self.assertIn("DUPLICATE_BILL_SUBMISSION", codes)
            self.assertGreaterEqual(len(res["repeated_charges"]), 1)
            self.assertGreaterEqual(len(res["duplicate_bills"]), 1)


if __name__ == "__main__":
    unittest.main()
