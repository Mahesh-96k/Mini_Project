import os
import sys
import io
import unittest
from unittest.mock import MagicMock
from datetime import datetime
from PIL import Image, ImageDraw

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from flask import Flask
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, FieldCorrectionHistory, DuplicateRecord, TamperRecord
from models.notification import Notification
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from services.document_service import (
    validate_upload,
    save_and_ingest_document,
    process_medical_document,
    correct_extracted_field,
)


def create_synthetic_pdf():
    """Generates an in-memory PDF medical report with realistic clinical text."""
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(100, 750, "METRO CLINICAL PATHOLOGY LAB")
    c.setFont("Helvetica", 10)
    c.drawString(100, 735, "Hospital: Metro Care Diagnostic Centre")
    c.drawString(100, 720, "Doctor: Dr. Suresh Patil | MCI Reg: MCI-48192")
    c.drawString(100, 705, "Report Date: 14/11/2026 | Report No: RPT-88412")
    c.drawString(100, 690, "Patient Name: Ramesh Sharma | PID: PID-99214")
    c.drawString(100, 675, "--------------------------------------------------------")
    c.drawString(100, 655, "Test Name                  Result    Units    Reference Range")
    c.drawString(100, 640, "Fasting Blood Sugar        98        mg/dL    70 - 100")
    c.drawString(100, 625, "HbA1c                      5.4       %        4.0 - 5.6")
    c.drawString(100, 610, "Hemoglobin                 14.2      g/dL     12.0 - 17.5")
    c.drawString(100, 595, "Total Cholesterol          185       mg/dL    < 200")
    c.drawString(100, 580, "Serum Creatinine           0.9       mg/dL    0.6 - 1.2")
    c.drawString(100, 560, "Diagnosis: Normal routine biochemical profile.")
    c.drawString(100, 545, "Prescription: Tab Vitamin D3 once weekly.")
    c.save()
    buffer.seek(0)
    return buffer


def create_synthetic_image():
    """Generates an in-memory PNG medical report image."""
    img = Image.new("RGB", (600, 400), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 20), "APOLLO DIAGNOSTICS LABORATORY", fill=(0, 0, 0))
    draw.text((20, 45), "Patient Name: Anita Desai", fill=(0, 0, 0))
    draw.text((20, 70), "Doctor: Dr. Rajesh Roy", fill=(0, 0, 0))
    draw.text((20, 95), "Report Date: 15/11/2026", fill=(0, 0, 0))
    draw.text((20, 130), "Fasting Glucose: 110 mg/dL (Ref: 70 - 100)", fill=(0, 0, 0))
    draw.text((20, 160), "Hemoglobin: 13.5 g/dL (Ref: 12.0 - 17.5)", fill=(0, 0, 0))
    draw.text((20, 190), "Diagnosis: Mild Impaired Fasting Glycemia", fill=(0, 0, 0))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


class DocumentOCRModuleTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.upload_dir = os.path.join(PROJECT_ROOT, "test_uploads_tmp")
        os.makedirs(self.upload_dir, exist_ok=True)

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "test-secret-key-12345"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        self.app.config["UPLOAD_FOLDER"] = self.upload_dir

        db.init_app(self.app)
        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(dup_bp)
        self.app.register_blueprint(tamper_bp)

        # Mock portal endpoints for layout links
        @self.app.route("/")
        def home():
            return "Home Portal"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Test Users
            self.patient_user = User(
                username="pat_ramesh",
                email="ramesh@local.test",
                full_name="Ramesh Sharma",
                role="patient",
                is_active=True,
            )
            self.patient_user.set_password("Pass12345")

            self.patient_user_b = User(
                username="pat_anita",
                email="anita@local.test",
                full_name="Anita Desai",
                role="patient",
                is_active=True,
            )
            self.patient_user_b.set_password("Pass12345")

            self.reviewer_user = User(
                username="rev_doctor",
                email="rev@local.test",
                full_name="Dr. Auditor",
                role="reviewer",
                is_active=True,
            )
            self.reviewer_user.set_password("Pass12345")

            db.session.add_all([self.patient_user, self.patient_user_b, self.reviewer_user])
            db.session.commit()

            self.pat_a_id = self.patient_user.user_id
            self.pat_b_id = self.patient_user_b.user_id
            self.rev_id = self.reviewer_user.user_id

            # Seed Patient Profile for Patient A
            self.patient_record = Patient(
                user_id=self.pat_a_id,
                global_pid="MT-P-TEST0001",
                full_name="Ramesh Sharma",
            )
            db.session.add(self.patient_record)
            db.session.commit()
            self.patient_record_id = self.patient_record.patient_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

        # Clean test upload directory
        if os.path.exists(self.upload_dir):
            for fname in os.listdir(self.upload_dir):
                try:
                    os.remove(os.path.join(self.upload_dir, fname))
                except Exception:
                    pass
            try:
                os.rmdir(self.upload_dir)
            except Exception:
                pass

    def test_pdf_upload_and_extraction(self):
        """Verify uploading synthetic PDF, running OCR extraction, and populating clinical fields."""
        with self.app.app_context():
            pdf_stream = create_synthetic_pdf()

            # Emulate authenticated session
            with self.client.session_transaction() as sess:
                sess["user_id"] = self.pat_a_id
                sess["username"] = "pat_ramesh"
                sess["role"] = "patient"

            res = self.client.post("/documents/upload", data={
                "document_file": (pdf_stream, "ramesh_lab_report.pdf"),
                "document_type": "lab_report",
            }, follow_redirects=True)

            self.assertEqual(res.status_code, 200)

            # Verify document created in database
            doc = MedicalDocument.query.filter_by(uploader_id=self.pat_a_id).first()
            self.assertIsNotNone(doc)
            self.assertEqual(doc.processing_status, "extracted")
            self.assertEqual(doc.original_filename, "ramesh_lab_report.pdf")
            self.assertEqual(len(doc.sha256_hash), 64)
            self.assertGreater(doc.average_confidence, 0.0)

            # Verify extracted fields
            fields = {f.field_name: f.display_value for f in doc.extracted_fields.all()}
            self.assertIn("fasting_glucose", fields)
            self.assertEqual(fields["fasting_glucose"], "98")
            self.assertIn("hba1c", fields)
            self.assertEqual(fields["hba1c"], "5.4")
            self.assertIn("hemoglobin", fields)
            self.assertEqual(fields["hemoglobin"], "14.2")

            # Check confidence is stored per-field
            f_glucose = ExtractedField.query.filter_by(document_id=doc.document_id, field_name="fasting_glucose").first()
            self.assertGreater(f_glucose.confidence, 0.0)

    def test_image_upload_and_ocr(self):
        """Verify image ingestion (PNG), OCR processing, and field population."""
        with self.app.app_context():
            png_stream = create_synthetic_image()

            with self.client.session_transaction() as sess:
                sess["user_id"] = self.pat_a_id
                sess["username"] = "pat_ramesh"
                sess["role"] = "patient"

            res = self.client.post("/documents/upload", data={
                "document_file": (png_stream, "anita_report.png"),
                "document_type": "lab_report",
            }, follow_redirects=True)

            self.assertEqual(res.status_code, 200)

            doc = MedicalDocument.query.filter_by(original_filename="anita_report.png").first()
            self.assertIsNotNone(doc)
            self.assertEqual(doc.processing_status, "extracted")
            self.assertIn("Tesseract", doc.ocr_method)

    def test_invalid_extension_rejected(self):
        """Verify disallowed file extensions are rejected."""
        with self.app.app_context():
            bad_file = io.BytesIO(b"fake text content")

            with self.client.session_transaction() as sess:
                sess["user_id"] = self.pat_a_id
                sess["username"] = "pat_ramesh"
                sess["role"] = "patient"

            res = self.client.post("/documents/upload", data={
                "document_file": (bad_file, "malicious_script.sh"),
                "document_type": "lab_report",
            }, follow_redirects=True)

            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Unsupported file type", res.data)
            self.assertEqual(MedicalDocument.query.count(), 0)

    def test_spoofed_mime_signature_rejected(self):
        """Verify files with mismatched magic signatures are rejected."""
        with self.app.app_context():
            # A text file disguised as a PDF
            spoofed_file = io.BytesIO(b"Hello world, I am not a real PDF!")

            with self.client.session_transaction() as sess:
                sess["user_id"] = self.pat_a_id
                sess["username"] = "pat_ramesh"
                sess["role"] = "patient"

            res = self.client.post("/documents/upload", data={
                "document_file": (spoofed_file, "fake_report.pdf"),
                "document_type": "lab_report",
            }, follow_redirects=True)

            self.assertIn(b"File content does not match", res.data)
            self.assertEqual(MedicalDocument.query.count(), 0)

    def test_missing_fields_handling(self):
        """Verify fields not present in document are stored as None/N/A without hallucination."""
        with self.app.app_context():
            user = User.query.get(self.pat_a_id)
            pdf_stream = create_synthetic_pdf()
            mock_storage = MagicMock()
            mock_storage.filename = "sparse_report.pdf"
            mock_storage.read.return_value = pdf_stream.getvalue()
            mock_storage.seek.return_value = None

            doc = save_and_ingest_document(
                uploader=user,
                file_storage=mock_storage,
                upload_folder=self.upload_dir,
            )
            process_medical_document(doc.document_id)

            # Blood Pressure was not in create_synthetic_pdf()
            bp_field = ExtractedField.query.filter_by(document_id=doc.document_id, field_name="blood_pressure").first()
            self.assertIsNotNone(bp_field)
            self.assertIsNone(bp_field.extracted_value)
            self.assertEqual(bp_field.display_value, "N/A")
            self.assertEqual(bp_field.confidence, 0.0)

    def test_manual_field_correction_and_audit_history(self):
        """Verify manual correction updates display value, leaves original intact, and writes history."""
        with self.app.app_context():
            user = User.query.get(self.pat_a_id)
            reviewer = User.query.get(self.rev_id)

            pdf_stream = create_synthetic_pdf()
            mock_storage = MagicMock()
            mock_storage.filename = "report_to_edit.pdf"
            mock_storage.read.return_value = pdf_stream.getvalue()
            mock_storage.seek.return_value = None

            doc = save_and_ingest_document(
                uploader=user,
                file_storage=mock_storage,
                upload_folder=self.upload_dir,
            )
            process_medical_document(doc.document_id)

            f_glucose = ExtractedField.query.filter_by(document_id=doc.document_id, field_name="fasting_glucose").first()
            self.assertEqual(f_glucose.extracted_value, "98")
            self.assertFalse(f_glucose.is_corrected)

            # Perform manual correction
            correct_extracted_field(
                field_id=f_glucose.field_id,
                new_value="105",
                editor=reviewer,
                reason="Doctor corrected fasting glucose reading",
            )

            # Reload field
            db.session.refresh(f_glucose)
            self.assertEqual(f_glucose.extracted_value, "98")  # Original preserved!
            self.assertEqual(f_glucose.corrected_value, "105")  # Corrected set!
            self.assertEqual(f_glucose.display_value, "105")
            self.assertTrue(f_glucose.is_corrected)
            self.assertEqual(f_glucose.corrected_by, reviewer.user_id)

            # Check history log
            history = FieldCorrectionHistory.query.filter_by(field_id=f_glucose.field_id).first()
            self.assertIsNotNone(history)
            self.assertEqual(history.old_value, "98")
            self.assertEqual(history.new_value, "105")
            self.assertEqual(history.changed_by, reviewer.user_id)
            self.assertEqual(history.reason, "Doctor corrected fasting glucose reading")

    def test_document_ownership_and_unauthorized_access(self):
        """Verify patients cannot access other patients' documents, while Reviewers can."""
        with self.app.app_context():
            user = User.query.get(self.pat_a_id)
            pdf_stream = create_synthetic_pdf()
            mock_storage = MagicMock()
            mock_storage.filename = "private_report.pdf"
            mock_storage.read.return_value = pdf_stream.getvalue()
            mock_storage.seek.return_value = None

            doc = save_and_ingest_document(
                uploader=user,
                file_storage=mock_storage,
                upload_folder=self.upload_dir,
            )

            # 1. Patient B attempts to preview Patient A's document -> 403 Forbidden
            with self.client.session_transaction() as sess:
                sess["user_id"] = self.pat_b_id
                sess["username"] = "pat_anita"
                sess["role"] = "patient"

            res = self.client.get(f"/documents/{doc.document_id}/preview")
            self.assertEqual(res.status_code, 403)

            # 2. Reviewer accesses Patient A's document -> 200 OK
            with self.client.session_transaction() as sess:
                sess["user_id"] = self.rev_id
                sess["username"] = "rev_doctor"
                sess["role"] = "reviewer"

            res = self.client.get(f"/documents/{doc.document_id}/preview")
            self.assertEqual(res.status_code, 200)

    def test_full_medical_report_intelligence_pipeline(self):
        """Verify all 16 Medical Report Intelligence capabilities end-to-end."""
        with self.app.app_context():
            pdf_stream = create_synthetic_pdf()
            with self.client.session_transaction() as sess:
                sess["user_id"] = self.pat_a_id
                sess["username"] = "pat_ramesh"
                sess["role"] = "patient"

            # Upload with document_type="auto" -> automatic classification
            res_up = self.client.post("/documents/upload", data={
                "document_file": (pdf_stream, "intel_test_report.pdf"),
                "document_type": "auto",
            }, follow_redirects=True)
            self.assertEqual(res_up.status_code, 200)

            doc = MedicalDocument.query.filter_by(original_filename="intel_test_report.pdf").first()
            self.assertIsNotNone(doc)
            self.assertEqual(doc.document_type, "lab_report")
            self.assertGreater(doc.average_confidence, 0.0)

            fields = {f.field_name: f for f in doc.extracted_fields.all()}
            self.assertEqual(fields["patient_name"].display_value, "Ramesh Sharma")
            self.assertEqual(fields["patient_id"].display_value, "PID-99214")
            self.assertIn("Suresh Patil", fields["doctor_name"].display_value)
            self.assertIn("Metro Care", fields["hospital_name"].display_value)
            self.assertIn("METRO CLINICAL PATHOLOGY LAB", fields["lab_name"].display_value)
            self.assertEqual(fields["report_date"].display_value, "2026-11-14")
            self.assertEqual(fields["report_no"].display_value, "RPT-88412")
            self.assertIn("Normal routine biochemical profile", fields["diagnosis"].display_value)
            self.assertEqual(fields["fasting_glucose"].unit, "mg/dL")
            self.assertEqual(fields["fasting_glucose"].reference_range, "70 - 100")

            # Extraction page includes edit link, classification, terminology, multilingual & summary UI
            html = res_up.data.decode("utf-8")
            self.assertIn("Correct / Edit Fields", html)
            self.assertIn("Classification:", html)
            self.assertIn("Standardized Medical Terminology", html)
            self.assertIn("Multilingual Extraction", html)
            self.assertIn("Medical Document Clinical Summary", html)

            # Summarization endpoint
            res_sum = self.client.post(f"/documents/{doc.document_id}/summarize")
            self.assertEqual(res_sum.status_code, 200)
            sum_json = res_sum.get_json()
            self.assertTrue(sum_json["success"])
            self.assertIn("Chief Laboratory Observations", sum_json["summary"])


if __name__ == "__main__":
    unittest.main()
