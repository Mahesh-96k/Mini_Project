import unittest
import uuid
from datetime import datetime, timezone
from app import app
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, TamperRecord
from models.national_registry import DoctorRegistryEntry, HospitalRegistryEntry, RegistryVerificationAudit
from services.national_registry_service import registry_service


class TestNationalRegistry(unittest.TestCase):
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
        self.admin_user = User.query.filter_by(username="admin_test_reg").first()
        if not self.admin_user:
            self.admin_user = User(
                username="admin_test_reg",
                email="admin_reg@example.com",
                full_name="Admin Reg Tester",
                role="admin",
                is_active=True,
            )
            self.admin_user.set_password("Admin@12345")
            db.session.add(self.admin_user)

        self.patient_user = User.query.filter_by(username="patient_test_reg").first()
        if not self.patient_user:
            self.patient_user = User(
                username="patient_test_reg",
                email="patient_reg@example.com",
                full_name="Patient Reg Tester",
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
                global_pid="PID-TEST-REG-01",
                full_name="Patient Reg Tester",
                gender="Male",
                phone="9876543210",
            )
            db.session.add(self.patient)
            db.session.commit()

        # Seed registries
        registry_service.seed_default_registries()

    def tearDown(self):
        db.session.rollback()
        self.app_context.pop()

    def test_01_seed_and_lookup_registries(self):
        """Test default seeding and lookup of doctor and hospital registries."""
        docs = DoctorRegistryEntry.query.all()
        hosps = HospitalRegistryEntry.query.all()
        self.assertGreaterEqual(len(docs), 5)
        self.assertGreaterEqual(len(hosps), 5)

        doc_arvind = DoctorRegistryEntry.query.filter_by(reg_number="KMC-45892").first()
        self.assertIsNotNone(doc_arvind)
        self.assertEqual(doc_arvind.full_name, "Dr. Arvind Rao")

        hosp_apex = HospitalRegistryEntry.query.filter_by(rohini_id="ROHINI-560001").first()
        self.assertIsNotNone(hosp_apex)
        self.assertEqual(hosp_apex.accreditation, "NABL")

    def test_02_verify_doctor_active_valid(self):
        """Test verification of a valid active registered medical practitioner."""
        # By exact reg
        res1 = registry_service.verify_doctor(doctor_name="Dr. Arvind Rao", reg_number="KMC-45892")
        self.assertTrue(res1["matched"])
        self.assertEqual(res1["status"], "VERIFIED")
        self.assertEqual(res1["risk_penalty"], 0.0)

        # By fuzzy name
        res2 = registry_service.verify_doctor(doctor_name="Priya Sharma")
        self.assertTrue(res2["matched"])
        self.assertEqual(res2["status"], "VERIFIED")

    def test_03_verify_doctor_suspended_license(self):
        """Test detection of practitioner with suspended medical council registration."""
        res = registry_service.verify_doctor(doctor_name="Dr. Suresh Patil", reg_number="KMC-99999")
        self.assertTrue(res["matched"])
        self.assertEqual(res["status"], "SUSPENDED")
        self.assertGreater(res["risk_penalty"], 50.0)

    def test_04_verify_doctor_not_found_or_mismatch(self):
        """Test rejection of unregistered fake doctor license or name mismatch."""
        # Fake reg number
        res_fake = registry_service.verify_doctor(doctor_name="Dr. Quack Unknown", reg_number="XYZ-999999")
        self.assertFalse(res_fake["matched"])
        self.assertEqual(res_fake["status"], "NOT_FOUND")
        self.assertGreater(res_fake["risk_penalty"], 30.0)

        # Name mismatch: reg belongs to Dr. Arvind Rao, but document says Dr. Fake Impostor
        res_mismatch = registry_service.verify_doctor(doctor_name="Dr. Donald Duck Impostor", reg_number="KMC-45892")
        self.assertEqual(res_mismatch["status"], "MISMATCH")
        self.assertGreaterEqual(res_mismatch["risk_penalty"], 60.0)

    def test_05_verify_hospital_valid_empanelled(self):
        """Test verification of accredited and empanelled hospital."""
        res = registry_service.verify_hospital(hospital_name="Apex Diagnostic Center", rohini_id="ROHINI-560001")
        self.assertTrue(res["matched"])
        self.assertEqual(res["status"], "VERIFIED")
        self.assertEqual(res["risk_penalty"], 0.0)

    def test_06_verify_hospital_blacklisted(self):
        """Test detection of blacklisted facility with penalty escalation."""
        res = registry_service.verify_hospital(hospital_name="City Care Hospital", rohini_id="ROHINI-600001")
        self.assertTrue(res["matched"])
        self.assertEqual(res["status"], "BLACKLISTED")
        self.assertGreaterEqual(res["risk_penalty"], 80.0)

    def test_07_document_cross_check_and_routes_rbac(self):
        """Test document registry cross-verification, tamper escalation, and web routes."""
        # Create test document
        doc = MedicalDocument(
            patient_id=self.patient.patient_id,
            uploader_id=self.admin_user.user_id,
            document_type="lab_report",
            original_filename="hospital_test_report.pdf",
            stored_filename=f"hospital_test_{uuid.uuid4().hex[:8]}.pdf",
            file_path="uploads/hospital_test_report.pdf",
            file_size_bytes=1024,
            mime_type="application/pdf",
            sha256_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            extracted_text_raw="Report from City Care Hospital ROHINI-600001 by Dr. Suresh Patil KMC-99999",
        )
        db.session.add(doc)
        db.session.commit()

        # Add extracted fields
        f1 = ExtractedField(document_id=doc.document_id, field_category="doctor", field_name="doctor_name", field_label="Doctor Name", extracted_value="Dr. Suresh Patil")
        f2 = ExtractedField(document_id=doc.document_id, field_category="doctor", field_name="doctor_reg_number", field_label="Doctor Reg", extracted_value="KMC-99999")
        f3 = ExtractedField(document_id=doc.document_id, field_category="hospital", field_name="hospital_name", field_label="Hospital Name", extracted_value="City Care Hospital")
        f4 = ExtractedField(document_id=doc.document_id, field_category="hospital", field_name="rohini_id", field_label="ROHINI ID", extracted_value="ROHINI-600001")
        db.session.add_all([f1, f2, f3, f4])
        db.session.commit()

        # Run verification
        res = registry_service.verify_document_registries(doc.document_id)
        self.assertTrue(res["success"])
        self.assertEqual(res["doctor_result"]["status"], "SUSPENDED")
        self.assertEqual(res["hospital_result"]["status"], "BLACKLISTED")
        self.assertGreaterEqual(res["fraud_risk_score"], 80.0)

        # Check DB audit persistence
        audit = RegistryVerificationAudit.query.filter_by(document_id=doc.document_id).first()
        self.assertIsNotNone(audit)
        self.assertEqual(audit.doctor_status, "SUSPENDED")
        self.assertEqual(audit.hospital_status, "BLACKLISTED")

        # Check TamperRecords generated
        tampers = TamperRecord.query.filter_by(document_id=doc.document_id).all()
        tamper_types = [t.detection_type for t in tampers]
        self.assertIn("fake_doctor_license", tamper_types)
        self.assertIn("blacklisted_facility", tamper_types)

        # Test Web Routes with admin session
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_user.user_id
            sess["role"] = "admin"

        # Dashboard
        resp_dash = self.client.get("/registry/dashboard")
        self.assertEqual(resp_dash.status_code, 200)
        self.assertIn(b"Doctor Registry", resp_dash.data)

        # Inspect Document
        resp_insp = self.client.get(f"/registry/inspect/{doc.document_id}")
        self.assertEqual(resp_insp.status_code, 200)
        self.assertIn(b"High Fraud Risk", resp_insp.data)

        # Lookup API
        resp_api = self.client.get("/registry/api/lookup/doctor?query=KMC-45892")
        self.assertEqual(resp_api.status_code, 200)
        json_data = resp_api.get_json()
        self.assertEqual(json_data["status"], "VERIFIED")

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()


if __name__ == "__main__":
    unittest.main()
