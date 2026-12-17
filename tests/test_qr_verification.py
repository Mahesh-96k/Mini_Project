"""
Unit and Integration Tests for Module 16:
Secure QR-Code Document Verification & Digital Signature Authentication
"""

import os
import json
import unittest
from datetime import datetime, date, timedelta
from flask import Flask

from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument
from models.qr_verification import DocumentDigitalCertificate, QRScanVerificationLog
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.qr_routes import qr_bp
from services.qr_verification_service import (
    issue_digital_certificate,
    verify_document_qr,
    revoke_digital_certificate,
    compute_payload_signature,
)


class TestQRVerification(unittest.TestCase):
    def setUp(self):
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        template_dir = os.path.join(base_dir, "templates")
        static_dir = os.path.join(base_dir, "static")

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "qr-verification-test-secret-key-16"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(qr_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Users
            self.u_doctor = User(
                username="dr_crypto",
                email="doctor_qr@meditrust.test",
                full_name="Dr. Verification Specialist",
                role="doctor",
                is_active=True,
            )
            self.u_doctor.set_password("DoctorPass123!")

            self.u_pat_a = User(
                username="patient_qr_a",
                email="patient_qr_a@meditrust.test",
                full_name="Patient QR A",
                role="patient",
                is_active=True,
            )
            self.u_pat_a.set_password("PatientPass123!")

            self.u_pat_b = User(
                username="patient_qr_b",
                email="patient_qr_b@meditrust.test",
                full_name="Patient QR B",
                role="patient",
                is_active=True,
            )
            self.u_pat_b.set_password("PatientPass123!")

            db.session.add_all([self.u_doctor, self.u_pat_a, self.u_pat_b])
            db.session.commit()

            self.doctor_id = self.u_doctor.user_id
            self.pat_a_uid = self.u_pat_a.user_id
            self.pat_b_uid = self.u_pat_b.user_id

            # Seed Patients
            self.pat_a = Patient(
                user_id=self.pat_a_uid,
                full_name="Patient QR A",
                global_pid="PAT-QR-001",
                date_of_birth=date(1985, 3, 20),
                gender="male",
            )
            self.pat_b = Patient(
                user_id=self.pat_b_uid,
                full_name="Patient QR B",
                global_pid="PAT-QR-002",
                date_of_birth=date(1990, 8, 14),
                gender="female",
            )
            db.session.add_all([self.pat_a, self.pat_b])
            db.session.commit()

            self.pat_a_id = self.pat_a.patient_id
            self.pat_b_id = self.pat_b.patient_id

            # Seed Medical Document
            self.doc_a = MedicalDocument(
                patient_id=self.pat_a_id,
                uploader_id=self.doctor_id,
                original_filename="sealed_biochemical_report.pdf",
                stored_filename="sealed_biochem_001.pdf",
                file_path="/fake/path/sealed_biochem_001.pdf",
                file_size_bytes=2048,
                mime_type="application/pdf",
                sha256_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                extracted_text_raw="Pathology Lab Report: Complete Blood Count & Renal Panel Normal."
            )
            db.session.add(self.doc_a)
            db.session.commit()

            self.doc_a_id = self.doc_a.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_issue_digital_certificate(self):
        """Test cryptographic certificate issuance, token generation, and signature verification."""
        with self.app.app_context():
            res = issue_digital_certificate(self.doc_a_id, issuer_name="Apollo Hospital Certified Diagnostics")
            self.assertTrue(res.get("success"))
            self.assertIn("verification_token", res)
            self.assertIn("signature", res)

            # Check database persistence
            cert = DocumentDigitalCertificate.query.filter_by(document_id=self.doc_a_id).first()
            self.assertIsNotNone(cert)
            self.assertEqual(cert.issuer_name, "Apollo Hospital Certified Diagnostics")
            self.assertFalse(cert.is_revoked)
            self.assertEqual(cert.digital_signature, res["signature"])

    def test_02_verify_authentic_qr(self):
        """Test validation of an untampered document matching its digital seal."""
        with self.app.app_context():
            issue_res = issue_digital_certificate(self.doc_a_id)
            qr_payload = issue_res["qr_payload_json"]

            # Run verification
            ver_res = verify_document_qr(self.doc_a_id, qr_payload_raw=qr_payload)
            self.assertTrue(ver_res["is_valid"])
            self.assertEqual(ver_res["verification_status"], "AUTHENTIC")
            self.assertEqual(len(ver_res["discrepancies"]), 0)

            # Check scan log
            logs = QRScanVerificationLog.query.filter_by(document_id=self.doc_a_id).all()
            self.assertEqual(len(logs), 1)
            self.assertTrue(logs[0].is_valid)
            self.assertEqual(logs[0].verification_status, "AUTHENTIC")

    def test_03_detect_tampered_document_hash(self):
        """Test detection of post-signing document modification (tampered content)."""
        with self.app.app_context():
            issue_res = issue_digital_certificate(self.doc_a_id)
            qr_payload = issue_res["qr_payload_json"]

            # Tamper the document's SHA-256 hash in DB (simulating modified file content)
            doc = MedicalDocument.query.get(self.doc_a_id)
            doc.sha256_hash = "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
            db.session.commit()

            ver_res = verify_document_qr(self.doc_a_id, qr_payload_raw=qr_payload)
            self.assertFalse(ver_res["is_valid"])
            self.assertEqual(ver_res["verification_status"], "TAMPERED_CONTENT")
            self.assertTrue(any("Cryptographic hash mismatch" in d for d in ver_res["discrepancies"]))

    def test_04_detect_identity_mismatch_and_forged_sig(self):
        """Test detection of forged signatures and swapped patient QR codes."""
        with self.app.app_context():
            issue_res = issue_digital_certificate(self.doc_a_id)
            payload_data = json.loads(issue_res["qr_payload_json"])

            # 1. Forged Signature (tampered signature string)
            tampered_data = dict(payload_data)
            tampered_data["sig"] = "0000000000000000000000000000000000000000000000000000000000000000"
            ver_forged = verify_document_qr(self.doc_a_id, qr_payload_raw=json.dumps(tampered_data))
            self.assertFalse(ver_forged["is_valid"])
            self.assertEqual(ver_forged["verification_status"], "INVALID_SIGNATURE")

            # 2. Identity Mismatch (valid signature for patient B pasted on patient A's report)
            data_pat_b = dict(payload_data)
            data_pat_b["patient_pid"] = "PAT-QR-002"  # Patient B's PID
            data_pat_b.pop("sig")
            # Sign legally for Patient B
            data_pat_b["sig"] = compute_payload_signature(data_pat_b, secret_key="qr-verification-test-secret-key-16")
            
            ver_identity = verify_document_qr(self.doc_a_id, qr_payload_raw=json.dumps(data_pat_b))
            self.assertFalse(ver_identity["is_valid"])
            self.assertEqual(ver_identity["verification_status"], "IDENTITY_MISMATCH")

    def test_05_revoke_certificate(self):
        """Test certificate revocation and subsequent scan rejection."""
        with self.app.app_context():
            issue_res = issue_digital_certificate(self.doc_a_id)
            qr_payload = issue_res["qr_payload_json"]

            # Revoke certificate
            rev_res = revoke_digital_certificate(self.doc_a_id, reason="Diagnostic analyzer calibration error detected")
            self.assertTrue(rev_res.get("success"))

            # Verify scan rejects revoked cert
            ver_res = verify_document_qr(self.doc_a_id, qr_payload_raw=qr_payload)
            self.assertFalse(ver_res["is_valid"])
            self.assertEqual(ver_res["verification_status"], "REVOKED")
            self.assertTrue(any("REVOKED" in d for d in ver_res["discrepancies"]))

    def test_06_public_and_rest_api_endpoints(self):
        """Test public verification view and JSON REST APIs."""
        with self.app.app_context():
            issue_res = issue_digital_certificate(self.doc_a_id)
            token = issue_res["verification_token"]

        # 1. Public Verification HTML Screen
        resp_public = self.client.get(f"/qr/verify/{token}")
        self.assertEqual(resp_public.status_code, 200)
        self.assertIn(b"Authentic Medical Document", resp_public.data)

        # 2. Public API endpoint
        resp_api = self.client.get(f"/qr/api/verify/{token}")
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data["is_valid"])
        self.assertEqual(data["verification_status"], "AUTHENTIC")

        # 3. Document status API
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"
        resp_status = self.client.get(f"/qr/api/status/{self.doc_a_id}")
        self.assertEqual(resp_status.status_code, 200)
        status_data = resp_status.get_json()
        self.assertTrue(status_data["has_certificate"])

    def test_07_rbac_document_certificate_access(self):
        """Test RBAC controls on document certificates."""
        with self.app.app_context():
            issue_digital_certificate(self.doc_a_id)

        # Doctor can view
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"
        resp_doc = self.client.get(f"/qr/status/{self.doc_a_id}")
        self.assertEqual(resp_doc.status_code, 200)

        # Owner Patient can view
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_a_uid
            sess["role"] = "patient"
        resp_owner = self.client.get(f"/qr/status/{self.doc_a_id}")
        self.assertEqual(resp_owner.status_code, 200)

        # Other Patient is rejected (403)
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_b_uid
            sess["role"] = "patient"
        resp_other = self.client.get(f"/qr/status/{self.doc_a_id}")
        self.assertEqual(resp_other.status_code, 403)


if __name__ == "__main__":
    unittest.main()
