import os
import unittest
from datetime import date, datetime
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument
from models.clinical_nlp import ClinicalNLPEntity
from services.clinical_nlp_service import clinical_nlp_service


class TestClinicalNLP(unittest.TestCase):
    def setUp(self):
        os.environ["DATABASE_URL"] = "sqlite:///:memory:"
        os.environ["WTF_CSRF_ENABLED"] = "false"
        os.environ["TESTING"] = "true"

        from app import app
        self.app = app
        self.app.config["TESTING"] = True
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["WTF_CSRF_ENABLED"] = False
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed test users
            self.doctor = User(
                username="dr_nlp_clinician",
                email="doctor_nlp@meditrust.org",
                full_name="Dr. Clinical NLP Lead",
                role="doctor",
                is_active=True,
            )
            self.doctor.set_password("DoctorPass123!")

            self.patient_user = User(
                username="pat_nlp_patient",
                email="patient_nlp@meditrust.org",
                full_name="Arthur NLP Patient",
                role="patient",
                is_active=True,
            )
            self.patient_user.set_password("PatientPass123!")

            db.session.add_all([self.doctor, self.patient_user])
            db.session.commit()

            self.doctor_id = self.doctor.user_id
            self.patient_user_id = self.patient_user.user_id

            # Seed patient
            self.patient = Patient(
                user_id=self.patient_user_id,
                full_name="Arthur NLP Patient",
                global_pid="PAT-NLP-001",
                date_of_birth=date(1982, 11, 25),
                gender="male",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_id = self.patient.patient_id

            # Sample clinical text
            self.sample_text = (
                "CITY CARE HOSPITAL\n"
                "Dr. Rajesh Kumar MBBS MD Reg No KA-4421\n"
                "Patient diagnosed with Type 2 Diabetes Mellitus and Essential Hypertension.\n"
                "Rx Tab Metformin 500 mg 1-0-1 after food x 30 days.\n"
                "Tab Atorvastatin 20 mg 0-0-1 night before sleep.\n"
                "Investigation: Hemoglobin 14.2 g/dL, Fasting Blood Sugar 110 mg/dL.\n"
                "Ultrasound of Abdomen revealed normal Liver and Kidneys."
            )

            # Seed document in DB
            self.doc = MedicalDocument(
                patient_id=self.patient_id,
                uploader_id=self.doctor_id,
                original_filename="clinical_summary_rx.pdf",
                stored_filename="nlp_doc_01.pdf",
                file_path="/tmp/clinical_summary_rx.pdf",
                file_size_bytes=2048,
                mime_type="application/pdf",
                sha256_hash="hash_nlp_001",
                document_type="discharge_summary",
                extracted_text_raw=self.sample_text,
            )
            db.session.add(self.doc)
            db.session.commit()
            self.doc_id = self.doc.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_extract_diagnoses_with_icd10(self):
        """Test extraction of clinical diagnoses with mapped ICD-10 codes."""
        text = "Patient presenting with Acute Coronary Syndrome and Chronic Kidney Disease."
        entities = clinical_nlp_service.extract_clinical_entities(text)
        diag_entities = [e for e in entities if e["category"] == "DIAGNOSIS"]
        self.assertGreaterEqual(len(diag_entities), 2)
        codes = [e["standard_code"] for e in diag_entities]
        self.assertIn("I24.9", codes)  # ACS
        self.assertIn("N18.9", codes)  # CKD

    def test_02_extract_medications_with_rxnorm(self):
        """Test extraction of pharmaceuticals with mapped RxNorm codes."""
        text = "Advised to continue Tab Metformin 500mg and Tab Atorvastatin 20mg."
        entities = clinical_nlp_service.extract_clinical_entities(text)
        med_entities = [e for e in entities if e["category"] == "MEDICATION"]
        self.assertGreaterEqual(len(med_entities), 2)
        med_names = [e["text"].lower() for e in med_entities]
        self.assertIn("metformin", med_names)
        self.assertIn("atorvastatin", med_names)

    def test_03_extract_dosage_and_sig_schedules(self):
        """Test extraction of dosage strengths and administration schedules."""
        text = "Take 500 mg 1-0-1 after food x 30 days."
        entities = clinical_nlp_service.extract_clinical_entities(text)
        dosage_entities = [e for e in entities if e["category"] == "DOSAGE_SIG"]
        self.assertGreaterEqual(len(dosage_entities), 2)
        matched_texts = [e["text"].lower() for e in dosage_entities]
        self.assertTrue(any("500 mg" in t for t in matched_texts))
        self.assertTrue(any("1-0-1" in t for t in matched_texts))

    def test_04_extract_observations_and_anatomy(self):
        """Test extraction of laboratory observations and anatomical sites."""
        text = "Laboratory showed Hemoglobin 14.2 g/dL. CT Brain scan showed normal Liver and Kidneys."
        entities = clinical_nlp_service.extract_clinical_entities(text)
        obs = [e for e in entities if e["category"] == "OBSERVATION"]
        anat = [e for e in entities if e["category"] == "ANATOMICAL_SITE"]
        self.assertGreaterEqual(len(obs), 1)
        self.assertGreaterEqual(len(anat), 2)
        self.assertEqual(obs[0]["standard_code"], "718-7")  # Hemoglobin LOINC

    def test_05_annotate_text_with_markup(self):
        """Test annotate_text_with_markup wraps entities in valid HTML mark tags."""
        text = "Patient diagnosed with Type 2 Diabetes taking Metformin."
        entities = clinical_nlp_service.extract_clinical_entities(text)
        annotated = clinical_nlp_service.annotate_text_with_markup(text, entities)
        self.assertIn('<mark class="entity-badge entity-diagnosis"', annotated)
        self.assertIn('<mark class="entity-badge entity-medication"', annotated)
        self.assertIn("Type 2 Diabetes", annotated)
        self.assertIn("Metformin", annotated)

    def test_06_database_persist_entities_and_audit(self):
        """Test full database extraction pipeline persists ClinicalNLPEntity rows and audit log."""
        with self.app.app_context():
            res = clinical_nlp_service.extract_and_persist_entities(self.doc_id)
            self.assertTrue(res["success"])
            self.assertGreaterEqual(res["total_entities"], 5)

            # Check DB rows
            db_entities = ClinicalNLPEntity.query.filter_by(document_id=self.doc_id).all()
            self.assertEqual(len(db_entities), res["total_entities"])

            # Check Audit Log
            audit = AuditTrailLog.query.filter_by(action_type="CLINICAL_NLP_EXTRACTED").first()
            self.assertIsNotNone(audit)

    def test_07_nlp_routes_and_rbac(self):
        """Test web routes, dashboard views, REST APIs, and RBAC security."""
        # 1. Unauthenticated access redirects
        resp_unauth = self.client.get(f"/nlp/inspect/{self.doc_id}")
        self.assertEqual(resp_unauth.status_code, 302)

        # 2. Login as Doctor
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        resp_inspect = self.client.get(f"/nlp/inspect/{self.doc_id}")
        self.assertEqual(resp_inspect.status_code, 200)
        self.assertIn(b"Clinical NLP Diagnostic Entity Extraction", resp_inspect.data)

        # 3. Trigger re-extract POST
        resp_extract = self.client.post(f"/nlp/extract/{self.doc_id}", follow_redirects=True)
        self.assertEqual(resp_extract.status_code, 200)

        # 4. JSON API entities
        resp_api_ent = self.client.get(f"/nlp/api/entities/{self.doc_id}")
        self.assertEqual(resp_api_ent.status_code, 200)
        data = resp_api_ent.get_json()
        self.assertTrue(data.get("success"))
        self.assertIn("categories", data["data"])

        # 5. JSON API raw text extract POST
        resp_api_text = self.client.post("/nlp/api/extract", json={"text": "Type 2 Diabetes treated with Metformin 500mg"})
        self.assertEqual(resp_api_text.status_code, 200)
        text_data = resp_api_text.get_json()
        self.assertTrue(text_data.get("success"))
        self.assertGreater(text_data["total_entities"], 0)


if __name__ == "__main__":
    unittest.main()
