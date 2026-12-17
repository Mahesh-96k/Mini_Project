"""
Unit and Integration Tests for Module 15:
Medical Terminology & LOINC / ICD-10 / RxNorm Coding Normalization
"""

import os
import unittest
from datetime import datetime, date
from flask import Flask

from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.terminology import MedicalConceptMapping, DocumentCodeTag
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.terminology_routes import terminology_bp
from services.terminology_service import (
    seed_default_terminologies,
    normalize_term,
    tag_document_concepts,
    get_document_standard_codes,
    search_concepts,
)


class TestTerminologyService(unittest.TestCase):
    def setUp(self):
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        template_dir = os.path.join(base_dir, "templates")
        static_dir = os.path.join(base_dir, "static")

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "terminology-test-secret-key-15"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(terminology_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Create test users
            self.u_admin = User(
                username="admin_term",
                email="admin_term@meditrust.test",
                full_name="Admin Terminology",
                role="admin",
                is_active=True,
            )
            self.u_admin.set_password("AdminPass123!")

            self.u_doctor = User(
                username="dr_normalizer",
                email="doctor_term@meditrust.test",
                full_name="Dr. Normalizer",
                role="doctor",
                is_active=True,
            )
            self.u_doctor.set_password("DoctorPass123!")

            self.u_pat_a = User(
                username="pat_a_term",
                email="pat_a_term@meditrust.test",
                full_name="Patient A",
                role="patient",
                is_active=True,
            )
            self.u_pat_a.set_password("PatientPass123!")

            self.u_pat_b = User(
                username="pat_b_term",
                email="pat_b_term@meditrust.test",
                full_name="Patient B",
                role="patient",
                is_active=True,
            )
            self.u_pat_b.set_password("PatientPass123!")

            db.session.add_all([self.u_admin, self.u_doctor, self.u_pat_a, self.u_pat_b])
            db.session.commit()

            self.admin_id = self.u_admin.user_id
            self.doctor_id = self.u_doctor.user_id
            self.pat_a_uid = self.u_pat_a.user_id
            self.pat_b_uid = self.u_pat_b.user_id

            # Seed Patients
            self.pat_a = Patient(
                user_id=self.pat_a_uid,
                full_name="Patient A",
                global_pid="PAT-TERM-001",
                date_of_birth=date(1980, 5, 15),
                gender="male",
            )
            self.pat_b = Patient(
                user_id=self.pat_b_uid,
                full_name="Patient B",
                global_pid="PAT-TERM-002",
                date_of_birth=date(1992, 9, 21),
                gender="female",
            )
            db.session.add_all([self.pat_a, self.pat_b])
            db.session.commit()

            self.pat_a_id = self.pat_a.patient_id
            self.pat_b_id = self.pat_b.patient_id

            # Seed document for patient A
            self.doc_a = MedicalDocument(
                patient_id=self.pat_a_id,
                uploader_id=self.doctor_id,
                original_filename="comprehensive_lab_report.pdf",
                stored_filename="comp_report_01.pdf",
                file_path="/fake/path/comp_report_01.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="hash_term_001",
                extracted_text_raw="Clinical Summary: Patient diagnosed with Type 2 Diabetes and Essential Hypertension. Prescribed Metformin 500mg and Lisinopril 10mg daily."
            )
            db.session.add(self.doc_a)
            db.session.commit()

            self.doc_a_id = self.doc_a.document_id

            # Seed extracted fields
            f1 = ExtractedField(
                document_id=self.doc_a_id,
                field_category="lab_test",
                field_name="fbs",
                field_label="Fasting Blood Sugar",
                extracted_value="142",
                unit="mg/dL",
                reference_range="70-99",
                confidence=0.98,
            )
            f2 = ExtractedField(
                document_id=self.doc_a_id,
                field_category="lab_test",
                field_name="hba1c",
                field_label="Glycated Hemoglobin (HbA1c)",
                extracted_value="8.4",
                unit="%",
                reference_range="4.0-5.6",
                confidence=0.95,
            )
            f3 = ExtractedField(
                document_id=self.doc_a_id,
                field_category="lab_test",
                field_name="creatinine",
                field_label="Serum Creatinine",
                extracted_value="1.1",
                unit="mg/dL",
                reference_range="0.6-1.2",
                confidence=0.94,
            )
            db.session.add_all([f1, f2, f3])
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_seed_terminology_knowledge_base(self):
        """Test seeding of LOINC, ICD-10, and RxNorm knowledge base mappings."""
        with self.app.app_context():
            count = seed_default_terminologies()
            self.assertGreater(count, 0)

            # Verify mappings exist for each system
            loinc_count = MedicalConceptMapping.query.filter_by(standard_system="LOINC").count()
            icd_count = MedicalConceptMapping.query.filter_by(standard_system="ICD-10").count()
            rx_count = MedicalConceptMapping.query.filter_by(standard_system="RxNorm").count()

            self.assertGreater(loinc_count, 10)
            self.assertGreater(icd_count, 10)
            self.assertGreater(rx_count, 8)

    def test_02_normalize_loinc_lab_exact_and_fuzzy(self):
        """Test normalizing laboratory test names to standard LOINC codes."""
        with self.app.app_context():
            # Exact match
            res1 = normalize_term("Fasting Blood Sugar", standard_system="LOINC")
            self.assertTrue(res1["matched"])
            self.assertEqual(res1["code"], "1558-6")
            self.assertEqual(res1["standard_system"], "LOINC")

            # Fuzzy / alias match
            res2 = normalize_term("Glycated Hemoglobin", standard_system="LOINC")
            self.assertTrue(res2["matched"])
            self.assertEqual(res2["code"], "4548-4")

            # Dirty OCR token match
            res3 = normalize_term("Serum Creatinne", standard_system="LOINC")
            self.assertTrue(res3["matched"])
            self.assertEqual(res3["code"], "2160-0")

            # Electrolyte match
            res4 = normalize_term("Serum Potassium", standard_system="LOINC")
            self.assertTrue(res4["matched"])
            self.assertEqual(res4["code"], "2823-3")

    def test_03_normalize_icd10_diagnosis(self):
        """Test normalizing clinical diagnoses to ICD-10 codes."""
        with self.app.app_context():
            res1 = normalize_term("Type 2 Diabetes Mellitus", standard_system="ICD-10")
            self.assertTrue(res1["matched"])
            self.assertEqual(res1["code"], "E11.9")

            res2 = normalize_term("High Blood Pressure", standard_system="ICD-10")
            self.assertTrue(res2["matched"])
            self.assertEqual(res2["code"], "I10")

            res3 = normalize_term("Acute MI", standard_system="ICD-10")
            self.assertTrue(res3["matched"])
            self.assertEqual(res3["code"], "I21.9")

    def test_04_normalize_rxnorm_medication(self):
        """Test normalizing prescription drugs to RxNorm codes."""
        with self.app.app_context():
            res1 = normalize_term("Metformin", standard_system="RxNorm")
            self.assertTrue(res1["matched"])
            self.assertEqual(res1["code"], "6809")

            res2 = normalize_term("Paracetamol", standard_system="RxNorm")
            self.assertTrue(res2["matched"])
            self.assertEqual(res2["code"], "161")

            res3 = normalize_term("Lipitor", standard_system="RxNorm")
            self.assertTrue(res3["matched"])
            self.assertEqual(res3["code"], "83367")

    def test_05_tag_document_concepts(self):
        """Test document-wide concept scanning, ontology normalization and tag persistence."""
        with self.app.app_context():
            summary = tag_document_concepts(self.doc_a_id)
            self.assertGreater(summary["tagged_count"], 0)
            self.assertGreater(summary["loinc_count"], 0)
            self.assertGreater(summary["icd10_count"], 0)
            self.assertGreater(summary["rxnorm_count"], 0)

            # Retrieve tags from database
            tags = get_document_standard_codes(self.doc_a_id)
            codes = [t["code"] for t in tags]
            self.assertIn("1558-6", codes)  # Fasting glucose
            self.assertIn("4548-4", codes)  # HbA1c
            self.assertIn("2160-0", codes)  # Creatinine
            self.assertIn("E11.9", codes)   # Type 2 Diabetes from text
            self.assertIn("6809", codes)    # Metformin from text

    def test_06_browser_and_api_endpoints(self):
        """Test REST API normalization, concept search, and browser view."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        # 1. Browser view
        resp_view = self.client.get("/terminology/")
        self.assertEqual(resp_view.status_code, 200)
        self.assertIn(b"Standard Medical Ontologies", resp_view.data)

        # 2. Normalize API
        resp_norm = self.client.get("/terminology/api/normalize?term=Platelet+Count&system=LOINC")
        self.assertEqual(resp_norm.status_code, 200)
        data = resp_norm.get_json()
        self.assertTrue(data["matched"])
        self.assertEqual(data["code"], "777-3")

        # 3. Search API
        resp_search = self.client.get("/terminology/api/search?q=cholesterol")
        self.assertEqual(resp_search.status_code, 200)
        search_data = resp_search.get_json()
        self.assertGreater(search_data["count"], 0)

    def test_07_rbac_document_terminology_access(self):
        """Test access controls on document terminology tags."""
        with self.app.app_context():
            tag_document_concepts(self.doc_a_id)

        # Doctor can view
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"
        resp_doc = self.client.get(f"/terminology/document/{self.doc_a_id}")
        self.assertEqual(resp_doc.status_code, 200)

        # Owner patient can view
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_a_uid
            sess["role"] = "patient"
        resp_owner = self.client.get(f"/terminology/document/{self.doc_a_id}")
        self.assertEqual(resp_owner.status_code, 200)

        # Other patient is unauthorized (403)
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_b_uid
            sess["role"] = "patient"
        resp_other = self.client.get(f"/terminology/document/{self.doc_a_id}")
        self.assertEqual(resp_other.status_code, 403)


if __name__ == "__main__":
    unittest.main()
