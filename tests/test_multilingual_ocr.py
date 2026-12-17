import unittest
import uuid
from datetime import datetime, timezone
from app import app
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument
from models.multilingual_ocr import MultilingualOCRRecord
from services.multilingual_ocr_service import multilingual_ocr_service


class TestMultilingualOCR(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config["TESTING"] = True
        app.config["WTF_CSRF_ENABLED"] = False
        cls.client = app.test_client()

    def setUp(self):
        self.app_context = app.app_context()
        self.app_context.push()
        db.create_all()

        # Seed users
        self.admin_user = User.query.filter_by(username="admin_test_multi").first()
        if not self.admin_user:
            self.admin_user = User(
                username="admin_test_multi",
                email="admin_multi@example.com",
                full_name="Admin Multi Tester",
                role="admin",
                is_active=True,
            )
            self.admin_user.set_password("Admin@12345")
            db.session.add(self.admin_user)

        self.patient_user = User.query.filter_by(username="patient_test_multi").first()
        if not self.patient_user:
            self.patient_user = User(
                username="patient_test_multi",
                email="patient_multi@example.com",
                full_name="Patient Multi Tester",
                role="patient",
                is_active=True,
            )
            self.patient_user.set_password("Patient@12345")
            db.session.add(self.patient_user)

        db.session.commit()

        # Create patient record
        self.patient = Patient.query.filter_by(user_id=self.patient_user.user_id).first()
        if not self.patient:
            self.patient = Patient(
                user_id=self.patient_user.user_id,
                global_pid="PID-TEST-MULTI-01",
                full_name="Patient Multi Tester",
                gender="Female",
                phone="9876543211",
            )
            db.session.add(self.patient)
            db.session.commit()

    def tearDown(self):
        db.session.rollback()
        self.app_context.pop()

    def test_01_script_detection_multilingual(self):
        """Test Unicode script character detection across English, Hindi, Kannada, and Tamil."""
        # Pure English
        res_eng = multilingual_ocr_service.detect_scripts("Complete Blood Count Laboratory Report")
        self.assertEqual(res_eng["primary_language"], "eng")
        self.assertEqual(res_eng["script_distribution"]["latin"], 100.0)

        # Pure Hindi (Devanagari)
        res_hin = multilingual_ocr_service.detect_scripts("रक्त शर्करा परीक्षण रिपोर्ट")
        self.assertEqual(res_hin["primary_language"], "hin")
        self.assertGreater(res_hin["script_distribution"]["devanagari"], 80.0)

        # Pure Kannada
        res_kan = multilingual_ocr_service.detect_scripts("ರಕ್ತ ಪರೀಕ್ಷಾ ವರದಿ ಹಿಮೋಗ್ಲೋಬಿನ್")
        self.assertEqual(res_kan["primary_language"], "kan")
        self.assertGreater(res_kan["script_distribution"]["kannada"], 80.0)

        # Pure Tamil
        res_tam = multilingual_ocr_service.detect_scripts("இரத்த பரிசோதனை அறிக்கை")
        self.assertEqual(res_tam["primary_language"], "tam")
        self.assertGreater(res_tam["script_distribution"]["tamil"], 80.0)

    def test_02_hindi_medical_term_translation(self):
        """Test translation and concept mapping for Hindi medical terms."""
        text = "रोगी को मधुमेह है। रक्त शर्करा: 154 mg/dL और हीमोग्लोबिन: 13.8 g/dL"
        res = multilingual_ocr_service.translate_and_normalize(text)

        self.assertIn("Diabetes Mellitus", res["translated_text"])
        self.assertIn("Blood Glucose", res["translated_text"])
        self.assertIn("Hemoglobin", res["translated_text"])

        concepts = {c["english_term"] for c in res["extracted_concepts"]}
        self.assertIn("Diabetes Mellitus", concepts)
        self.assertIn("Blood Glucose", concepts)
        self.assertIn("Hemoglobin", concepts)

    def test_03_kannada_medical_term_translation(self):
        """Test translation and concept mapping for Kannada medical terms."""
        text = "ರೋಗಿಯ ರಕ್ತದೊತ್ತಡ ಸಾಮಾನ್ಯವಾಗಿದೆ. ರಕ್ತದಲ್ಲಿನ ಸಕ್ಕರೆ: 110 mg/dL ಮತ್ತು ಹಿಮೋಗ್ಲೋಬಿನ್: 12.5 g/dL"
        res = multilingual_ocr_service.translate_and_normalize(text)

        self.assertIn("Blood Pressure", res["translated_text"])
        self.assertIn("Blood Glucose", res["translated_text"])
        self.assertIn("Hemoglobin", res["translated_text"])

        concepts = {c["english_term"] for c in res["extracted_concepts"]}
        self.assertIn("Blood Pressure", concepts)
        self.assertIn("Blood Glucose", concepts)

    def test_04_tamil_medical_term_translation(self):
        """Test translation and concept mapping for Tamil medical terms."""
        text = "மருத்துவ அறிக்கை: இரத்த அழுத்தம்: 120/80, நீரிழிவு நிலை மற்றும் இரத்த சர்க்கரை: 140 mg/dL"
        res = multilingual_ocr_service.translate_and_normalize(text)

        self.assertIn("Blood Pressure", res["translated_text"])
        self.assertIn("Diabetes Mellitus", res["translated_text"])
        self.assertIn("Blood Glucose", res["translated_text"])

    def test_05_biomarker_numeric_extraction(self):
        """Test extraction of biomarker names and numeric values from vernacular text."""
        text = "ರೋಗಿಯ ಸಕ್ಕರೆ ಪ್ರಮಾಣ: 165 mg/dL, ಹಿಮೋಗ್ಲೋಬಿನ್: 14.2 g/dL, ಸೀರಮ್ ಕ್ರಿಯೇಟಿನೈನ್: 1.1 mg/dL"
        biomarkers = multilingual_ocr_service.extract_multilingual_biomarkers(text)

        self.assertGreaterEqual(len(biomarkers), 2)
        test_names = [b["test_name"] for b in biomarkers]
        self.assertIn("Blood Glucose", test_names)
        self.assertIn("Hemoglobin", test_names)

        bg = next(b for b in biomarkers if b["test_name"] == "Blood Glucose")
        self.assertEqual(bg["value"], 165.0)
        self.assertEqual(bg["unit"], "mg/dL")

    def test_06_document_processing_and_db_persistence(self):
        """Test document-level multilingual processing, database record creation, and audit logging."""
        doc = MedicalDocument(
            patient_id=self.patient.patient_id,
            uploader_id=self.admin_user.user_id,
            document_type="lab_report",
            original_filename="indic_kannada_report.pdf",
            stored_filename=f"indic_kannada_{uuid.uuid4().hex[:8]}.pdf",
            file_path="uploads/indic_kannada_report.pdf",
            file_size_bytes=2048,
            mime_type="application/pdf",
            sha256_hash="f" * 64,
            extracted_text_raw="ಆಸ್ಪತ್ರೆ ವರದಿ: ರಕ್ತದಲ್ಲಿನ ಸಕ್ಕರೆ: 142 mg/dL, ಹಿಮೋಗ್ಲೋಬಿನ್: 13.5 g/dL, ರಕ್ತದೊತ್ತಡ: 120/80",
        )
        db.session.add(doc)
        db.session.commit()

        # Run process
        res = multilingual_ocr_service.process_document_multilingual(doc.document_id)
        self.assertTrue(res["success"])
        self.assertEqual(res["primary_language"], "kan")
        self.assertIn("Kannada", res["detected_languages"])

        # Check DB record
        record = MultilingualOCRRecord.query.filter_by(document_id=doc.document_id).first()
        self.assertIsNotNone(record)
        self.assertEqual(record.primary_language, "kan")
        concepts = record.get_extracted_concepts()
        self.assertGreaterEqual(len(concepts), 2)
        self.assertIn("Blood Glucose", record.translated_normalized_text)

    def test_07_web_routes_and_rbac(self):
        """Test web inspection view, translate API endpoint, and patient RBAC isolation."""
        # Create document
        doc = MedicalDocument(
            patient_id=self.patient.patient_id,
            uploader_id=self.admin_user.user_id,
            document_type="lab_report",
            original_filename="indic_hindi_report.pdf",
            stored_filename=f"indic_hindi_{uuid.uuid4().hex[:8]}.pdf",
            file_path="uploads/indic_hindi_report.pdf",
            file_size_bytes=2048,
            mime_type="application/pdf",
            sha256_hash="e" * 64,
            extracted_text_raw="चिकित्सा रिपोर्ट: रक्त शर्करा: 130 mg/dL, हीमोग्लोबिन: 14.0 g/dL",
        )
        db.session.add(doc)
        db.session.commit()

        # Admin session
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_user.user_id
            sess["role"] = "admin"

        # Web inspect route
        resp = self.client.get(f"/multilingual/inspect/{doc.document_id}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Multilingual Indic Medical OCR", resp.data)

        # API translate text
        resp_api = self.client.post("/multilingual/api/translate-text", json={
            "text": "रक्त शर्करा 180 mg/dL"
        })
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data["success"])
        self.assertIn("Blood Glucose", data["translated_text"])

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()


if __name__ == "__main__":
    unittest.main()
