import os
import sys
import io
import unittest
from datetime import datetime, date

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
    DuplicateRecord,
    TamperRecord,
    VerificationCase,
    DocumentRiskEvaluation,
)

from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.risk_routes import risk_bp
from routes.verification_routes import verify_bp

from services.pdf_report_generator import generate_forensic_pdf_report
import pymupdf


class PDFReportGeneratorTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "pdf-report-test-secret-key-12"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(risk_bp)
        self.app.register_blueprint(verify_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Admin / Reviewer
            self.u_reviewer = User(
                username="dr_sharma_reviewer",
                email="sharma@forensics.org",
                full_name="Dr. Alok Sharma",
                role="reviewer",
                is_active=True,
            )
            self.u_reviewer.set_password("ReviewerPass123!")

            # Seed Patient User A
            self.u_patient_a = User(
                username="sunita_patient_a",
                email="sunita@example.com",
                full_name="Sunita Patil",
                role="patient",
                is_active=True,
            )
            self.u_patient_a.set_password("PatientPass123!")

            # Seed Patient User B
            self.u_patient_b = User(
                username="vikram_patient_b",
                email="vikram@example.com",
                full_name="Vikram Verma",
                role="patient",
                is_active=True,
            )
            self.u_patient_b.set_password("PatientPass123!")

            db.session.add_all([self.u_reviewer, self.u_patient_a, self.u_patient_b])
            db.session.commit()

            # Seed Patient records
            self.pat_a = Patient(
                user_id=self.u_patient_a.user_id,
                full_name="Sunita Patil",
                global_pid="PAT-SUN-001",
                date_of_birth=date(1988, 5, 14),
                gender="female",
            )
            self.pat_b = Patient(
                user_id=self.u_patient_b.user_id,
                full_name="Vikram Verma",
                global_pid="PAT-VIK-002",
                date_of_birth=date(1992, 11, 20),
                gender="male",
            )
            db.session.add_all([self.pat_a, self.pat_b])
            db.session.commit()

            # 1. Clean Document
            self.clean_doc = MedicalDocument(
                uploader_id=self.u_patient_a.user_id,
                patient_id=self.pat_a.patient_id,
                original_filename="Sunita_Clean_Blood_Report.pdf",
                stored_filename="sunita_clean_01.pdf",
                file_path="uploads/sunita_clean_01.pdf",
                mime_type="application/pdf",
                file_size_bytes=10240,
                sha256_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                phash="1100110011001100",
                document_type="lab_report",
                upload_timestamp=datetime(2026, 10, 15, 10, 30),
                processing_status="completed",
                verification_status="verified",
                tamper_risk_level="low",
                tamper_risk_score=5.0,
            )
            db.session.add(self.clean_doc)
            db.session.commit()

            # Extracted Fields for Clean Doc
            f1 = ExtractedField(
                document_id=self.clean_doc.document_id,
                field_category="lab_test",
                field_name="fasting_glucose",
                field_label="Fasting Blood Sugar",
                extracted_value="92.0",
                unit="mg/dL",
                reference_range="70 - 100",
                confidence=0.98,
            )
            f2 = ExtractedField(
                document_id=self.clean_doc.document_id,
                field_category="lab_test",
                field_name="serum_creatinine",
                field_label="Serum Creatinine",
                extracted_value="0.9",
                unit="mg/dL",
                reference_range="0.6 - 1.2",
                confidence=0.95,
            )
            db.session.add_all([f1, f2])
            db.session.commit()

            # 2. Tampered / Fraudulent Document
            self.fraud_doc = MedicalDocument(
                uploader_id=self.u_patient_b.user_id,
                patient_id=self.pat_b.patient_id,
                original_filename="Vikram_Forged_Discharge_Summary.pdf",
                stored_filename="vikram_forged_02.pdf",
                file_path="uploads/vikram_forged_02.pdf",
                mime_type="application/pdf",
                file_size_bytes=20480,
                sha256_hash="d7a8fbb307d7809469ca9abec0003e0ffd2b93ff5199684128f6e80b12b5fb01",
                phash="1111000011110000",
                document_type="discharge_summary",
                upload_timestamp=datetime(2026, 11, 10, 14, 0),
                processing_status="completed",
                verification_status="flagged_fraudulent",
                tamper_risk_level="critical",
                tamper_risk_score=85.0,
            )
            db.session.add(self.fraud_doc)
            db.session.commit()

            # Tamper record
            tamper_rec = TamperRecord(
                document_id=self.fraud_doc.document_id,
                detection_type="font_inconsistency",
                severity="critical",
                confidence_score=0.95,
                evidence_description="Font size and typeface anomalies detected in patient diagnosis block",
                page_number=1,
                analysis_status="flagged",
                detected_at=datetime(2026, 11, 10, 14, 5),
            )
            db.session.add(tamper_rec)

            # Verification Case Rejection
            vcase = VerificationCase(
                document_id=self.fraud_doc.document_id,
                reviewer_id=self.u_reviewer.user_id,
                previous_status="pending",
                decision="flagged_fraudulent",
                notes="Critical font mismatch and synthetic ELA compression artifacts detected. Splicing suspected.",
                rejection_reason="Forensic tamper signatures detected",
                created_at=datetime(2026, 11, 11, 16, 30),
            )
            db.session.add(vcase)
            db.session.commit()

            self.clean_doc_id = self.clean_doc.document_id
            self.fraud_doc_id = self.fraud_doc.document_id
            self.reviewer_id = self.u_reviewer.user_id
            self.patient_a_id = self.u_patient_a.user_id
            self.patient_b_id = self.u_patient_b.user_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_generate_clean_report_pdf(self):
        """Test generating a forensic verification PDF for a clean report."""
        with self.app.app_context():
            pdf_buf = generate_forensic_pdf_report(self.clean_doc_id)
            self.assertIsInstance(pdf_buf, io.BytesIO)
            pdf_bytes = pdf_buf.getvalue()

            # Verify size and PDF magic bytes
            self.assertGreater(len(pdf_bytes), 2048, "PDF should be greater than 2KB")
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"), "File must start with standard %PDF- header")

    def test_02_generate_tampered_flagged_report_pdf(self):
        """Test generating a forensic verification PDF for a high-risk / flagged fraudulent report."""
        with self.app.app_context():
            pdf_buf = generate_forensic_pdf_report(self.fraud_doc_id)
            self.assertIsInstance(pdf_buf, io.BytesIO)
            pdf_bytes = pdf_buf.getvalue()

            self.assertGreater(len(pdf_bytes), 2048)
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"))

    def test_03_pdf_content_validation(self):
        """Use PyMuPDF to extract text from generated PDF and verify core forensic contents."""
        with self.app.app_context():
            pdf_buf = generate_forensic_pdf_report(self.clean_doc_id)
            pdf_bytes = pdf_buf.getvalue()

            # Open with pymupdf
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            self.assertGreaterEqual(len(doc), 1, "PDF should have at least 1 page")

            full_text = ""
            for page in doc:
                full_text += page.get_text()

            # Check required sections and strings
            self.assertIn("MediTrust", full_text)
            self.assertIn("Forensic", full_text)
            self.assertIn("Sunita Patil", full_text)
            self.assertIn("PAT-SUN-001", full_text)
            self.assertIn("MediTrust Diagnostic Network", full_text)
            self.assertIn("UNIFIED FRAUD RISK SCORE", full_text)
            self.assertIn("MEDICAL ETHICS", full_text)
            self.assertIn("DIGITAL INTEGRITY SIGNATURE", full_text)
            doc.close()

    def test_04_download_pdf_route_reviewer_authorized(self):
        """Test downloading forensic PDF report as authorized reviewer."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "dr_sharma_reviewer"

        response = self.client.get(f"/risk/{self.clean_doc_id}/pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
        self.assertIn(f"MediTrust_Forensic_Report_{self.clean_doc_id}", response.headers.get("Content-Disposition", ""))
        self.assertTrue(response.data.startswith(b"%PDF-"))

    def test_05_download_pdf_route_patient_ownership_rbac(self):
        """Test patient RBAC: patient A can download their report, patient B is blocked (403)."""
        # Sunita Patil (Patient A) accessing her own doc
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_a_id
            sess["role"] = "patient"
            sess["username"] = "sunita_patient_a"

        resp_own = self.client.get(f"/risk/{self.clean_doc_id}/pdf")
        self.assertEqual(resp_own.status_code, 200)

        # Vikram Verma (Patient B) attempting to access Patient A's report
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_b_id
            sess["role"] = "patient"
            sess["username"] = "vikram_patient_b"

        resp_forbidden = self.client.get(f"/risk/{self.clean_doc_id}/pdf")
        self.assertEqual(resp_forbidden.status_code, 403)

    def test_06_audit_trail_logging_on_pdf_export(self):
        """Verify that downloading a forensic PDF creates an audit trail entry."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "dr_sharma_reviewer"

        self.client.get(f"/risk/{self.fraud_doc_id}/pdf")

        with self.app.app_context():
            log = AuditTrailLog.query.filter_by(action_type="EXPORT_FORENSIC_PDF").first()
            self.assertIsNotNone(log)
            self.assertEqual(log.user_id, self.reviewer_id)
            self.assertIn(f"Document #{self.fraud_doc_id}", log.details)

    def test_07_document_route_pdf_shortcut(self):
        """Test that /documents/<id>/report/pdf redirects properly to the PDF download endpoint."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "dr_sharma_reviewer"

        response = self.client.get(f"/documents/{self.clean_doc_id}/report/pdf", follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertTrue(response.data.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
