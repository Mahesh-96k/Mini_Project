import os
import unittest
from datetime import date, datetime
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, TamperRecord
from models.abha_link import ABHAProfile
from services.abha_service import (
    abha_service,
    validate_abha_number,
    validate_abha_address,
)


class TestABHAIntegration(unittest.TestCase):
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
                username="dr_abha_officer",
                email="doctor_abha@meditrust.org",
                full_name="Dr. ABHA Verification Officer",
                role="doctor",
                is_active=True,
            )
            self.doctor.set_password("DoctorPass123!")

            self.patient_user = User(
                username="pat_abha_citizen",
                email="patient_abha@meditrust.org",
                full_name="Rahul Sharma",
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
                full_name="Rahul Sharma",
                global_pid="PAT-ABHA-001",
                date_of_birth=date(1985, 4, 12),
                gender="male",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_id = self.patient.patient_id

            # Seed document for patient
            self.doc_matching = MedicalDocument(
                patient_id=self.patient_id,
                uploader_id=self.doctor_id,
                original_filename="rahul_blood_test.pdf",
                stored_filename="rahul_01.pdf",
                file_path="/tmp/rahul_blood_test.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="hash_matching_abha_001",
                document_type="lab_report",
            )
            self.doc_mismatched = MedicalDocument(
                patient_id=self.patient_id,
                uploader_id=self.doctor_id,
                original_filename="forged_patient_report.pdf",
                stored_filename="forged_01.pdf",
                file_path="/tmp/forged_patient_report.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="hash_mismatched_abha_001",
                document_type="lab_report",
            )
            db.session.add_all([self.doc_matching, self.doc_mismatched])
            db.session.commit()

            self.doc_matching_id = self.doc_matching.document_id
            self.doc_mismatched_id = self.doc_mismatched.document_id

            # Seed ExtractedField for names
            self.f_match = ExtractedField(
                document_id=self.doc_matching_id,
                field_category="patient",
                field_name="patient_name",
                field_label="Patient Name",
                extracted_value="Rahul Sharma",
            )
            self.f_mismatch = ExtractedField(
                document_id=self.doc_mismatched_id,
                field_category="patient",
                field_name="patient_name",
                field_label="Patient Name",
                extracted_value="Vijay Mallya",
            )
            db.session.add_all([self.f_match, self.f_mismatch])
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_validate_abha_number_and_address(self):
        """Test validation helpers for 14-digit ABHA number and address handles."""
        self.assertTrue(validate_abha_number("14-1234-5678-9012"))
        self.assertTrue(validate_abha_number("91-9876-5432-1098"))
        self.assertFalse(validate_abha_number("12345678901234"))  # unhyphenated
        self.assertFalse(validate_abha_number("14-1234-5678-ABCD"))  # letters

        self.assertTrue(validate_abha_address("rahul.sharma@abdm"))
        self.assertTrue(validate_abha_address("pooja_patil@sbx"))
        self.assertFalse(validate_abha_address("rahul@gmail.com"))  # non-abdm handle

    def test_02_request_abha_otp_sandbox(self):
        """Test sandbox ABDM M1 flow sends OTP and generates transaction ID."""
        res = abha_service.request_abha_otp("14-1234-5678-9012", auth_method="mobile_otp")
        self.assertTrue(res["success"])
        self.assertIn("txn_id", res)
        self.assertTrue(res["txn_id"].startswith("TXN-ABDM-"))

    def test_03_verify_abha_otp_and_link_patient(self):
        """Test sandbox ABDM M2/M3 flow verifies OTP and links ABHAProfile to patient."""
        with self.app.app_context():
            req_res = abha_service.request_abha_otp("14-1234-5678-9012")
            txn_id = req_res["txn_id"]

            ver_res = abha_service.verify_abha_otp(txn_id, "123456", self.patient_id)
            self.assertTrue(ver_res["success"])
            self.assertEqual(ver_res["profile"]["full_name"], "Rahul Sharma")
            self.assertTrue(ver_res["profile"]["is_verified"])

            # Verify DB persistence
            profile = ABHAProfile.query.filter_by(patient_id=self.patient_id).first()
            self.assertIsNotNone(profile)
            self.assertEqual(profile.abha_number, "14-1234-5678-9012")
            self.assertEqual(profile.kyc_status, "verified")

            # Verify audit trail
            audit = AuditTrailLog.query.filter_by(action_type="ABHA_LINKED").first()
            self.assertIsNotNone(audit)

    def test_04_verify_abha_otp_invalid_code(self):
        """Test OTP verification fails gracefully on incorrect pin."""
        req_res = abha_service.request_abha_otp("14-1234-5678-9012")
        ver_res = abha_service.verify_abha_otp(req_res["txn_id"], "999999", self.patient_id)
        self.assertFalse(ver_res["success"])
        self.assertIn("Invalid OTP", ver_res["error"])

    def test_05_verify_document_against_abha_matching_name(self):
        """Test document matching ABHA verified identity returns is_match=True."""
        with self.app.app_context():
            # Link ABHA profile first
            req_res = abha_service.request_abha_otp("14-1234-5678-9012")
            abha_service.verify_abha_otp(req_res["txn_id"], "123456", self.patient_id)

            res = abha_service.verify_document_against_abha(self.doc_matching_id)
            self.assertTrue(res["success"])
            self.assertTrue(res["is_match"])
            self.assertGreaterEqual(res["similarity_percentage"], 90.0)

            # No tamper record created for matching name
            tamper = TamperRecord.query.filter_by(document_id=self.doc_matching_id, detection_type="identity_mismatch").first()
            self.assertIsNone(tamper)

    def test_06_verify_document_against_abha_mismatched_name(self):
        """Test document with mismatched patient name flags tampering and registers TamperRecord."""
        with self.app.app_context():
            # Link ABHA profile
            req_res = abha_service.request_abha_otp("14-1234-5678-9012")
            abha_service.verify_abha_otp(req_res["txn_id"], "123456", self.patient_id)

            res = abha_service.verify_document_against_abha(self.doc_mismatched_id)
            self.assertTrue(res["success"])
            self.assertFalse(res["is_match"])
            self.assertLess(res["similarity_percentage"], 50.0)

            # Verify critical TamperRecord registered in DB
            tamper = TamperRecord.query.filter_by(document_id=self.doc_mismatched_id, detection_type="identity_mismatch").first()
            self.assertIsNotNone(tamper)
            self.assertEqual(tamper.severity, "critical")
            self.assertIn("Vijay Mallya", tamper.evidence_description)

    def test_07_abha_routes_and_rbac(self):
        """Test web route access, JSON API endpoints, and RBAC authentication."""
        # 1. Unauthenticated access redirects
        resp_unauth = self.client.get(f"/abha/link/{self.patient_id}")
        self.assertEqual(resp_unauth.status_code, 302)

        # 2. Login as Patient
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_user_id
            sess["role"] = "patient"

        resp_view = self.client.get(f"/abha/link/{self.patient_id}")
        self.assertEqual(resp_view.status_code, 200)
        self.assertIn(b"ABHA Health Account Verification", resp_view.data)

        # 3. POST request OTP
        resp_req = self.client.post("/abha/request-otp", json={"abha_number": "14-1234-5678-9012"})
        self.assertEqual(resp_req.status_code, 200)
        data_req = resp_req.get_json()
        self.assertTrue(data_req["success"])

        # 4. POST verify OTP
        resp_ver = self.client.post("/abha/verify-otp", json={
            "txn_id": data_req["txn_id"],
            "otp": "123456",
            "patient_id": self.patient_id
        })
        self.assertEqual(resp_ver.status_code, 200)
        data_ver = resp_ver.get_json()
        self.assertTrue(data_ver["success"])

        # 5. GET profile API
        resp_prof = self.client.get(f"/abha/api/profile/{self.patient_id}")
        self.assertEqual(resp_prof.status_code, 200)
        prof_data = resp_prof.get_json()
        self.assertTrue(prof_data["success"])
        self.assertEqual(prof_data["profile"]["abha_number"], "14-1234-5678-9012")


if __name__ == "__main__":
    unittest.main()
