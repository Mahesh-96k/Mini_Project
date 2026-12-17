import os
import sys
import io
import unittest
from datetime import datetime, date, timedelta

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask, session
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import (
    MedicalDocument,
    ExtractedField,
    TamperRecord,
    BillingAuditRecord,
    PrescriptionConsistencyRecord,
    DuplicateRecord,
    DocumentVersion,
)
from models.notification import Notification
from models.insurance import InsuranceClaim

from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.risk_routes import risk_bp
from routes.billing_routes import billing_bp
from routes.insurance_routes import insurance_bp

from services.insurance_service import (
    adjudicate_insurance_claim,
    get_claim_verification_history,
    get_insurance_analytics,
)


class InsuranceClaimTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.upload_dir = os.path.join(PROJECT_ROOT, "test_ins_uploads_tmp")
        os.makedirs(self.upload_dir, exist_ok=True)
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "insurance-claims-test-secret-key-14"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        self.app.config["UPLOAD_FOLDER"] = self.upload_dir

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(risk_bp)
        self.app.register_blueprint(billing_bp)
        self.app.register_blueprint(insurance_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Claims Officer / Reviewer
            self.u_reviewer = User(
                username="officer_kapoor",
                email="kapoor@icicihealth.com",
                full_name="Rajesh Kapoor",
                role="reviewer",
                is_active=True,
            )
            self.u_reviewer.set_password("OfficerPass123!")

            # Seed Patient User A
            self.u_patient_a = User(
                username="meera_patient",
                email="meera@test.com",
                full_name="Meera Sen",
                role="patient",
                is_active=True,
            )
            self.u_patient_a.set_password("PatientPass123!")

            # Seed Patient User B
            self.u_patient_b = User(
                username="rohit_patient",
                email="rohit@test.com",
                full_name="Rohit Sharma",
                role="patient",
                is_active=True,
            )
            self.u_patient_b.set_password("PatientPass123!")

            db.session.add_all([self.u_reviewer, self.u_patient_a, self.u_patient_b])
            db.session.commit()

            # Seed Patient Profiles
            self.pat_a = Patient(
                user_id=self.u_patient_a.user_id,
                full_name="Meera Sen",
                global_pid="PAT-MEE-001",
                date_of_birth=date(1990, 7, 10),
                gender="female",
            )
            self.pat_b = Patient(
                user_id=self.u_patient_b.user_id,
                full_name="Rohit Sharma",
                global_pid="PAT-ROH-002",
                date_of_birth=date(1982, 4, 18),
                gender="male",
            )
            db.session.add_all([self.pat_a, self.pat_b])
            db.session.commit()

            # 1. Clean Invoice Document (Total ₹12,000)
            self.clean_bill_doc = MedicalDocument(
                uploader_id=self.u_patient_a.user_id,
                patient_id=self.pat_a.patient_id,
                original_filename="Meera_Clean_Hospital_Bill.pdf",
                stored_filename="meera_bill_01.pdf",
                file_path="uploads/meera_bill_01.pdf",
                mime_type="application/pdf",
                file_size_bytes=18400,
                sha256_hash="aaaa1111bbbb2222cccc3333dddd4444eeee5555ffff66667777888899990000",
                document_type="bill",
                upload_timestamp=datetime(2026, 11, 5, 11, 0),
                processing_status="completed",
                verification_status="verified",
                tamper_risk_level="low",
                tamper_risk_score=5.0,
            )
            db.session.add(self.clean_bill_doc)
            db.session.commit()

            # Fields for Clean Bill: Sum is ₹12,000, Total is ₹12,000
            fb1 = ExtractedField(
                document_id=self.clean_bill_doc.document_id,
                field_category="billing_item",
                field_name="line_item_consultation",
                field_label="Specialist Consultation",
                extracted_value="2000.00",
                confidence=0.98,
            )
            fb2 = ExtractedField(
                document_id=self.clean_bill_doc.document_id,
                field_category="billing_item",
                field_name="line_item_room",
                field_label="Private Room Charges",
                extracted_value="10000.00",
                confidence=0.97,
            )
            fb_tot = ExtractedField(
                document_id=self.clean_bill_doc.document_id,
                field_category="billing_total",
                field_name="total_amount",
                field_label="Grand Total",
                extracted_value="12000.00",
                confidence=0.99,
            )
            db.session.add_all([fb1, fb2, fb_tot])
            db.session.commit()

            # 2. Tampered Invoice Document (Tamper score 85.0)
            self.tampered_bill_doc = MedicalDocument(
                uploader_id=self.u_patient_a.user_id,
                patient_id=self.pat_a.patient_id,
                original_filename="Meera_Forged_Bill.pdf",
                stored_filename="meera_bill_forged_02.pdf",
                file_path="uploads/meera_bill_forged_02.pdf",
                mime_type="application/pdf",
                file_size_bytes=19200,
                sha256_hash="bbbb2222cccc3333dddd4444eeee5555ffff66667777888899990000aaaa1111",
                document_type="bill",
                upload_timestamp=datetime(2026, 11, 6, 15, 0),
                processing_status="completed",
                verification_status="flagged_fraudulent",
                tamper_risk_level="critical",
                tamper_risk_score=85.0,
            )
            db.session.add(self.tampered_bill_doc)
            db.session.commit()

            # Seed Claim 1: Clean Claim (Claimed ₹12,000)
            self.clean_claim = InsuranceClaim(
                claim_number="CLM-MED-2026-001",
                patient_id=self.pat_a.patient_id,
                policy_number="POL-STAR-88910",
                insurer_name="Star Health Insurance",
                claimed_amount=12000.0,
                bill_document_id=self.clean_bill_doc.document_id,
                adjudication_status="submitted",
                submitted_at=datetime(2026, 11, 7, 10, 0),
            )

            # Seed Claim 2: Inflated Claim (Claimed ₹35,000 against ₹12,000 invoice)
            self.inflated_claim = InsuranceClaim(
                claim_number="CLM-MED-2026-002",
                patient_id=self.pat_a.patient_id,
                policy_number="POL-MAX-99201",
                insurer_name="Max Bupa Healthcare",
                claimed_amount=35000.0,
                bill_document_id=self.clean_bill_doc.document_id,
                adjudication_status="submitted",
                submitted_at=datetime(2026, 11, 8, 12, 0),
            )

            # Seed Claim 3: Tampered Document Claim
            self.tampered_claim = InsuranceClaim(
                claim_number="CLM-MED-2026-003",
                patient_id=self.pat_a.patient_id,
                policy_number="POL-HDFC-77102",
                insurer_name="HDFC ERGO Health",
                claimed_amount=12000.0,
                bill_document_id=self.tampered_bill_doc.document_id,
                adjudication_status="submitted",
                submitted_at=datetime(2026, 11, 9, 14, 0),
            )

            db.session.add_all([self.clean_claim, self.inflated_claim, self.tampered_claim])
            db.session.commit()

            self.reviewer_id = self.u_reviewer.user_id
            self.u_patient_a_id = self.u_patient_a.user_id
            self.u_patient_b_id = self.u_patient_b.user_id
            self.patient_a_id = self.pat_a.patient_id
            self.patient_b_id = self.pat_b.patient_id
            self.clean_bill_doc_id = self.clean_bill_doc.document_id
            self.clean_claim_id = self.clean_claim.claim_id
            self.inflated_claim_id = self.inflated_claim.claim_id
            self.tampered_claim_id = self.tampered_claim.claim_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        if os.path.exists(self.upload_dir):
            import shutil
            shutil.rmtree(self.upload_dir, ignore_errors=True)

    def test_01_adjudicate_clean_claim(self):
        """Test clean insurance claim adjudication within invoice bounds."""
        with self.app.app_context():
            res = adjudicate_insurance_claim(self.clean_claim_id, adjudicator_user_id=self.reviewer_id)
            self.assertEqual(res["adjudication_status"], "approved")
            self.assertEqual(res["approved_amount"], 12000.0)
            self.assertEqual(res["fraud_risk_score"], 0.0)
            self.assertEqual(len(res["findings"]), 0)

    def test_02_adjudicate_inflated_claim(self):
        """Test claim inflation anomaly: claimed amount (₹35k) > stated invoice (₹12k)."""
        with self.app.app_context():
            res = adjudicate_insurance_claim(self.inflated_claim_id, adjudicator_user_id=self.reviewer_id)
            self.assertIn(res["adjudication_status"], ("flagged_audit", "rejected"))
            self.assertGreaterEqual(res["fraud_risk_score"], 35.0)
            self.assertTrue(any(f["category"] == "claimed_amount_inflation" for f in res["findings"]))

    def test_03_adjudicate_tampered_document_claim(self):
        """Test claim rejection when supporting invoice exhibits critical tampering."""
        with self.app.app_context():
            res = adjudicate_insurance_claim(self.tampered_claim_id, adjudicator_user_id=self.reviewer_id)
            self.assertEqual(res["adjudication_status"], "rejected")
            self.assertEqual(res["approved_amount"], 0.0)
            self.assertGreaterEqual(res["fraud_risk_score"], 35.0)
            self.assertTrue(any(f["category"] == "document_tampering_bill" for f in res["findings"]))

    def test_04_adjudicate_duplicate_policy_claim(self):
        """Test flagging recycled/duplicate claim submitted on same policy."""
        with self.app.app_context():
            # Create a duplicate claim submission under same policy
            dup_claim = InsuranceClaim(
                claim_number="CLM-MED-2026-DUP",
                patient_id=self.patient_a_id,
                policy_number="POL-STAR-88910",
                insurer_name="Star Health Insurance",
                claimed_amount=12000.0,
                bill_document_id=self.clean_bill_doc_id,
                adjudication_status="submitted",
                submitted_at=datetime(2026, 11, 10, 10, 0),
            )
            db.session.add(dup_claim)
            db.session.commit()

            res = adjudicate_insurance_claim(dup_claim.claim_id)
            self.assertTrue(any(f["category"] == "duplicate_policy_claim" for f in res["findings"]))
            self.assertGreaterEqual(res["fraud_risk_score"], 30.0)

    def test_05_claims_dashboard_and_detail_routes(self):
        """Test HTTP routes for /claims dashboard and /claims/<id> cockpit."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "officer_kapoor"

        resp_dash = self.client.get("/claims")
        self.assertEqual(resp_dash.status_code, 200)
        self.assertIn(b"Insurance Claim Adjudication", resp_dash.data)
        self.assertIn(b"CLM-MED-2026-001", resp_dash.data)

        resp_view = self.client.get(f"/claims/{self.clean_claim_id}")
        self.assertEqual(resp_view.status_code, 200)
        self.assertIn(b"Claim Financials & Patient Identification", resp_view.data)

    def test_06_patient_rbac_access_control(self):
        """Test patient RBAC: Meera can view her claim, Rohit gets 403."""
        # Meera accessing her claim
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u_patient_a_id
            sess["role"] = "patient"
            sess["username"] = "meera_patient"

        resp_own = self.client.get(f"/claims/{self.clean_claim_id}")
        self.assertEqual(resp_own.status_code, 200)

        # Rohit attempting to access Meera's claim
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u_patient_b_id
            sess["role"] = "patient"
            sess["username"] = "rohit_patient"

        resp_forbidden = self.client.get(f"/claims/{self.clean_claim_id}")
        self.assertEqual(resp_forbidden.status_code, 403)

    def test_07_claim_adjudication_api_and_audit_trail(self):
        """Test POST adjudication trigger logs audit trail and GET API returns JSON."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "officer_kapoor"

        resp_post = self.client.post(f"/claims/adjudicate/{self.clean_claim_id}", follow_redirects=False)
        self.assertEqual(resp_post.status_code, 302)

        with self.app.app_context():
            log = AuditTrailLog.query.filter_by(action_type="INSURANCE_CLAIM_ADJUDICATION").first()
            self.assertIsNotNone(log)
            self.assertEqual(log.user_id, self.reviewer_id)

        # GET API
        resp_api = self.client.get(f"/claims/api/{self.clean_claim_id}")
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["data"]["adjudication_status"], "approved")

    def test_08_missing_docs_patient_match_and_date_validation(self):
        """Tests missing supporting docs, patient identity mismatch on bill, and claim date anomalies."""
        with self.app.app_context():
            # 1. Missing supporting bill & missing discharge on ₹30k claim
            missing_claim = InsuranceClaim(
                claim_number="CLM-MISSING-008",
                patient_id=self.patient_a_id,
                policy_number="POL-MISS-100",
                insurer_name="Star Health Insurance",
                claimed_amount=30000.0,
                submitted_at=datetime(2026, 11, 12, 10, 0),
            )
            db.session.add(missing_claim)
            db.session.commit()

            res_miss = adjudicate_insurance_claim(missing_claim.claim_id)
            miss_cats = {f["category"] for f in res_miss["findings"]}
            self.assertIn("missing_document", miss_cats)
            self.assertGreaterEqual(res_miss["fraud_risk_score"], 50.0)

            # 2. Patient mismatch + claim submitted BEFORE bill service date
            mismatch_bill = MedicalDocument(
                uploader_id=self.u_patient_a_id,
                patient_id=self.patient_a_id,
                original_filename="wrong_patient_bill.pdf",
                stored_filename="wrong_patient_bill.pdf",
                file_path=os.path.join(self.upload_dir, "wrong_patient_bill.pdf"),
                mime_type="application/pdf",
                file_size_bytes=5000,
                sha256_hash="c" * 64,
                document_type="bill",
                report_date="2026-11-25",
            )
            db.session.add(mismatch_bill)
            db.session.commit()
            db.session.add_all([
                ExtractedField(document_id=mismatch_bill.document_id, field_category="patient", field_name="patient_name", field_label="Patient Name", extracted_value="Unrelated Third Party"),
                ExtractedField(document_id=mismatch_bill.document_id, field_category="billing_total", field_name="total_amount", field_label="Total", extracted_value="10000.00"),
                ExtractedField(document_id=mismatch_bill.document_id, field_category="billing_item", field_name="i1", field_label="Ward Charge", extracted_value="10000.00"),
            ])
            db.session.commit()

            date_bad_claim = InsuranceClaim(
                claim_number="CLM-MISMATCH-009",
                patient_id=self.patient_a_id,
                policy_number="POL-MISMATCH-200",
                insurer_name="HDFC ERGO Health",
                claimed_amount=10000.0,
                bill_document_id=mismatch_bill.document_id,
                submitted_at=datetime(2026, 11, 20, 10, 0),  # 5 days BEFORE bill service date Nov 25!
            )
            db.session.add(date_bad_claim)
            db.session.commit()

            res_bad = adjudicate_insurance_claim(date_bad_claim.claim_id)
            bad_cats = {f["category"] for f in res_bad["findings"]}
            self.assertIn("patient_identity_mismatch", bad_cats)
            self.assertIn("claim_before_service_date", bad_cats)

    def test_09_report_rx_comparison_repeated_charges_and_patterns(self):
        """Tests linked medical report & prescription comparison, repeated service charges, and suspicious patterns."""
        with self.app.app_context():
            bill_rep = MedicalDocument(
                uploader_id=self.u_patient_b_id,
                patient_id=self.patient_b_id,
                original_filename="rohit_bill.pdf",
                stored_filename="rohit_bill.pdf",
                file_path=os.path.join(self.upload_dir, "rohit_bill.pdf"),
                mime_type="application/pdf",
                file_size_bytes=8000,
                sha256_hash="d" * 64,
                document_type="bill",
            )
            rx_doc = MedicalDocument(
                uploader_id=self.u_patient_b_id,
                patient_id=self.patient_b_id,
                original_filename="rohit_rx.pdf",
                stored_filename="rohit_rx.pdf",
                file_path=os.path.join(self.upload_dir, "rohit_rx.pdf"),
                mime_type="application/pdf",
                file_size_bytes=4000,
                sha256_hash="e" * 64,
                document_type="prescription",
            )
            lab_doc = MedicalDocument(
                uploader_id=self.u_patient_b_id,
                patient_id=self.patient_b_id,
                original_filename="rohit_lab.pdf",
                stored_filename="rohit_lab.pdf",
                file_path=os.path.join(self.upload_dir, "rohit_lab.pdf"),
                mime_type="application/pdf",
                file_size_bytes=4000,
                sha256_hash="f" * 64,
                document_type="lab_report",
            )
            db.session.add_all([bill_rep, rx_doc, lab_doc])
            db.session.commit()

            # Bill has duplicate Dressing charges, phantom Thyroid Test, unprescribed Tab Rosuvastatin, AND inflated claimed amount!
            db.session.add_all([
                ExtractedField(document_id=bill_rep.document_id, field_category="billing_total", field_name="tot", field_label="Grand Total", extracted_value="5000.00"),
                ExtractedField(document_id=bill_rep.document_id, field_category="billing_item", field_name="i1", field_label="Wound Dressing", extracted_value="1000.00"),
                ExtractedField(document_id=bill_rep.document_id, field_category="billing_item", field_name="i2", field_label="Wound Dressing", extracted_value="1000.00"),
                ExtractedField(document_id=bill_rep.document_id, field_category="billing_item", field_name="i3", field_label="Thyroid Profile Test", extracted_value="1500.00"),
                ExtractedField(document_id=bill_rep.document_id, field_category="billing_item", field_name="i4", field_label="Tab Rosuvastatin 20mg", extracted_value="1500.00"),
                ExtractedField(document_id=rx_doc.document_id, field_category="prescription", field_name="m1", field_label="Medicine", extracted_value="Tab Metformin 500mg"),
                ExtractedField(document_id=lab_doc.document_id, field_category="lab_test", field_name="fbs", field_label="Fasting Blood Sugar", extracted_value="95 mg/dL"),
            ])
            db.session.commit()

            claim_complex = InsuranceClaim(
                claim_number="CLM-COMPLEX-010",
                patient_id=self.patient_b_id,
                policy_number="POL-COMPLEX-99",
                insurer_name="ICICI Lombard",
                claimed_amount=8000.0,  # Inflated vs 5000 bill!
                bill_document_id=bill_rep.document_id,
                prescription_document_id=rx_doc.document_id,
                lab_document_id=lab_doc.document_id,
                submitted_at=datetime(2026, 11, 20, 10, 0),
            )
            db.session.add(claim_complex)
            db.session.commit()

            res = adjudicate_insurance_claim(claim_complex.claim_id)
            cats = {f["category"] for f in res["findings"]}
            self.assertIn("repeated_service_charges", cats)
            self.assertIn("report_claim_mismatch", cats)
            self.assertIn("prescription_claim_mismatch", cats)
            self.assertIn("suspicious_claim_pattern", cats)
            self.assertEqual(res["adjudication_status"], "rejected")

    def test_10_claim_upload_history_and_analytics_dashboard(self):
        """Tests POST /claims/submit document upload, claim verification history, and analytics API/dashboard."""
        from reportlab.pdfgen import canvas as pdf_canvas
        pdf_buf = io.BytesIO()
        c = pdf_canvas.Canvas(pdf_buf)
        c.drawString(80, 720, "APOLLO HOSPITAL INVOICE")
        c.drawString(80, 700, "Patient Name: Meera Sen")
        c.drawString(80, 680, "Consultation Fee 800.00")
        c.drawString(80, 660, "Total Amount 800.00")
        c.save()
        pdf_buf.seek(0)

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.u_patient_a_id
            sess["role"] = "patient"
            sess["username"] = "meera_patient"

        resp_sub = self.client.post(
            "/claims/submit",
            data={
                "policy_number": "POL-UPLOAD-555",
                "insurer_name": "Star Health Insurance",
                "claimed_amount": "800.00",
                "bill_file": (pdf_buf, "meera_uploaded_bill.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(resp_sub.status_code, 200)
        self.assertIn(b"Claim Verification History", resp_sub.data)

        resp_dash = self.client.get("/claims")
        self.assertEqual(resp_dash.status_code, 200)
        self.assertIn(b"Claim Adjudication Breakdown", resp_dash.data)
        self.assertIn(b"Submit Insurance Claim", resp_dash.data)

        resp_analytics = self.client.get("/claims/api/analytics")
        self.assertEqual(resp_analytics.status_code, 200)
        ana = resp_analytics.get_json()["analytics"]
        self.assertGreaterEqual(ana["total_claims"], 4)

        resp_hist = self.client.get(f"/claims/api/{self.clean_claim_id}/history")
        self.assertEqual(resp_hist.status_code, 200)
        self.assertTrue(resp_hist.get_json()["success"])


if __name__ == "__main__":
    unittest.main()
