import os
import unittest
from datetime import date, datetime
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.clinical_nlp import ClinicalNLPEntity
from models.fhir_interop import FHIRExportLog
from services.fhir_service import fhir_service


class TestFHIRInterop(unittest.TestCase):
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
                username="dr_fhir_export",
                email="doctor_fhir@meditrust.org",
                full_name="Dr. Interoperability Lead",
                role="doctor",
                is_active=True,
            )
            self.doctor.set_password("DoctorPass123!")

            self.patient_user = User(
                username="pat_fhir_user",
                email="patient_fhir@meditrust.org",
                full_name="Alice FHIR Patient",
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
                full_name="Alice FHIR Patient",
                global_pid="PAT-FHIR-001",
                date_of_birth=date(1992, 5, 18),
                gender="female",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_id = self.patient.patient_id

            # Seed document
            self.doc = MedicalDocument(
                patient_id=self.patient_id,
                uploader_id=self.doctor_id,
                original_filename="complete_blood_count.pdf",
                stored_filename="stored_cbc_01.pdf",
                file_path="/tmp/complete_blood_count.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="hash_fhir_cbc_001",
                document_type="lab_report",
                extracted_text_raw="Complete Blood Count Hemoglobin 13.5 g/dL Platelets 220000",
            )
            db.session.add(self.doc)
            db.session.commit()
            self.doc_id = self.doc.document_id

            # Seed extracted lab fields
            self.f1 = ExtractedField(
                document_id=self.doc_id,
                field_category="lab_test",
                field_name="hb",
                field_label="Hemoglobin",
                extracted_value="13.5",
                unit="g/dL",
                reference_range="12.0 - 15.5",
                confidence=0.98,
            )
            self.f2 = ExtractedField(
                document_id=self.doc_id,
                field_category="lab_test",
                field_name="platelets",
                field_label="Platelet Count",
                extracted_value="220000",
                unit="/cumm",
                reference_range="150000 - 450000",
                confidence=0.96,
            )
            db.session.add_all([self.f1, self.f2])

            # Seed clinical entity (Medication)
            self.med = ClinicalNLPEntity(
                document_id=self.doc_id,
                entity_category="MEDICATION",
                entity_text="Metformin",
                confidence=0.95,
                standard_code="6809",
            )
            db.session.add(self.med)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_generate_fhir_patient_resource(self):
        """Test FHIR Patient resource generator produces compliant fields."""
        with self.app.app_context():
            pat = Patient.query.get(self.patient_id)
            res = fhir_service.generate_fhir_patient(pat)
            self.assertEqual(res["resourceType"], "Patient")
            self.assertEqual(res["id"], f"pat-{self.patient_id}")
            self.assertEqual(res["name"][0]["text"], "Alice FHIR Patient")
            self.assertEqual(res["gender"], "female")
            self.assertEqual(res["birthDate"], "1992-05-18")
            self.assertEqual(res["identifier"][0]["value"], "PAT-FHIR-001")

    def test_02_generate_fhir_observation_resource(self):
        """Test FHIR Observation resource generator for lab biomarker."""
        with self.app.app_context():
            f = ExtractedField.query.filter_by(field_name="hb").first()
            obs = fhir_service.generate_fhir_observation(f, self.patient_id)
            self.assertEqual(obs["resourceType"], "Observation")
            self.assertEqual(obs["status"], "final")
            self.assertEqual(obs["subject"]["reference"], f"Patient/pat-{self.patient_id}")
            self.assertEqual(obs["code"]["coding"][0]["system"], "http://loinc.org")
            self.assertEqual(obs["code"]["coding"][0]["code"], "718-7")
            self.assertEqual(obs["valueQuantity"]["value"], 13.5)
            self.assertEqual(obs["valueQuantity"]["unit"], "g/dL")

    def test_03_generate_fhir_medication_request(self):
        """Test FHIR MedicationRequest resource generator for prescribed pharmaceuticals."""
        with self.app.app_context():
            med = ClinicalNLPEntity.query.filter_by(entity_category="MEDICATION").first()
            med_res = fhir_service.generate_fhir_medication_request(med, self.patient_id)
            self.assertEqual(med_res["resourceType"], "MedicationRequest")
            self.assertEqual(med_res["status"], "active")
            self.assertEqual(med_res["intent"], "order")
            self.assertEqual(med_res["medicationCodeableConcept"]["coding"][0]["code"], "6809")

    def test_04_generate_fhir_diagnostic_report(self):
        """Test FHIR DiagnosticReport resource references observations correctly."""
        with self.app.app_context():
            doc = MedicalDocument.query.get(self.doc_id)
            obs_refs = [{"reference": "Observation/obs-1", "display": "Hemoglobin"}]
            report = fhir_service.generate_fhir_diagnostic_report(doc, obs_refs)
            self.assertEqual(report["resourceType"], "DiagnosticReport")
            self.assertEqual(report["status"], "final")
            self.assertEqual(len(report["result"]), 1)
            self.assertIn("Observation/obs-1", report["result"][0]["reference"])

    def test_05_generate_full_fhir_bundle(self):
        """Test generating full master FHIR document bundle and DB export logging."""
        with self.app.app_context():
            res = fhir_service.generate_fhir_bundle(self.doc_id, user_id=self.doctor_id)
            self.assertTrue(res["success"])
            bundle = res["bundle"]
            self.assertEqual(bundle["resourceType"], "Bundle")
            self.assertEqual(bundle["type"], "document")
            self.assertGreaterEqual(bundle["total"], 4)  # Patient + 2 Obs + 1 DiagReport + 1 MedRx

            # Check DB Export Log
            log = FHIRExportLog.query.filter_by(document_id=self.doc_id).first()
            self.assertIsNotNone(log)
            self.assertEqual(log.fhir_resource_type, "Bundle")

            # Check Audit Log
            audit = AuditTrailLog.query.filter_by(action_type="FHIR_BUNDLE_EXPORTED").first()
            self.assertIsNotNone(audit)

    def test_06_validate_fhir_resource(self):
        """Test FHIR schema validator checks structural requirements."""
        valid_bundle = {
            "resourceType": "Bundle",
            "id": "bundle-01",
            "type": "document",
            "entry": [{"resource": {"resourceType": "Patient", "id": "p-1"}}],
        }
        res_valid = fhir_service.validate_fhir_resource(valid_bundle)
        self.assertTrue(res_valid["valid"])
        self.assertEqual(len(res_valid["errors"]), 0)

        invalid_bundle = {"id": "bundle-bad"}  # missing resourceType
        res_inv = fhir_service.validate_fhir_resource(invalid_bundle)
        self.assertFalse(res_inv["valid"])
        self.assertIn("Missing mandatory 'resourceType' field.", res_inv["errors"])

    def test_07_fhir_routes_and_rbac(self):
        """Test FHIR web inspector, raw REST APIs, and RBAC authentication."""
        # 1. Unauthenticated access redirects
        resp_unauth = self.client.get(f"/fhir/inspect/{self.doc_id}")
        self.assertEqual(resp_unauth.status_code, 302)

        # 2. Login as Doctor
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        resp_inspect = self.client.get(f"/fhir/inspect/{self.doc_id}")
        self.assertEqual(resp_inspect.status_code, 200)
        self.assertIn(b"HL7 FHIR R4 Document Bundle", resp_inspect.data)

        # 3. GET FHIR Bundle API (mimetype check)
        resp_bundle = self.client.get(f"/fhir/r4/Bundle/{self.doc_id}")
        self.assertEqual(resp_bundle.status_code, 200)
        self.assertIn("application/fhir+json", resp_bundle.headers.get("Content-Type", ""))
        data = resp_bundle.get_json()
        self.assertEqual(data["resourceType"], "Bundle")

        # 4. GET FHIR Patient API
        resp_pat = self.client.get(f"/fhir/r4/Patient/{self.patient_id}")
        self.assertEqual(resp_pat.status_code, 200)
        pat_data = resp_pat.get_json()
        self.assertEqual(pat_data["resourceType"], "Patient")

        # 5. POST Validate API
        resp_val = self.client.post("/fhir/r4/validate", json={"resourceType": "Patient", "id": "p-test"})
        self.assertEqual(resp_val.status_code, 200)
        val_data = resp_val.get_json()
        self.assertTrue(val_data["valid"])


if __name__ == "__main__":
    unittest.main()
