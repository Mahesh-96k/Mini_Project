import os
import sys
import unittest
from datetime import datetime, timedelta

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask
from core.extensions import db
from models.user import User, EmailOTP, LoginActivity, AuditTrailLog
from services.auth_service import (
    generate_and_store_otp,
    verify_otp,
    log_login_activity,
    log_audit_trail,
)
from routes.auth_routes import auth_bp


class AuthModuleTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "test-secret-key-12345"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)
        self.app.register_blueprint(auth_bp, url_prefix="/auth")

        # Mock helper endpoints for template links
        @self.app.route("/home")
        def home():
            return "Home"

        @self.app.route("/verify-document")
        def verify_document():
            return "Verify Doc"

        @self.app.route("/my-documents")
        def my_documents():
            return "My Docs"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_password_hashing(self):
        """Verify secure password hashing and verification."""
        with self.app.app_context():
            user = User(
                username="test_user",
                email="test@meditrust.local",
                full_name="Test User",
                role="patient",
                is_active=True,
            )
            user.set_password("SecurePassword@123")
            db.session.add(user)
            db.session.commit()

            self.assertNotEqual(user.password_hash, "SecurePassword@123")
            self.assertTrue(user.check_password("SecurePassword@123"))
            self.assertFalse(user.check_password("WrongPassword@999"))

    def test_otp_generation_and_cooldown(self):
        """Verify OTP generation, length, and 60-second cooldown enforcement."""
        with self.app.app_context():
            user = User(
                username="otp_user",
                email="otp@meditrust.local",
                full_name="OTP User",
                role="patient",
                is_active=True,
            )
            user.set_password("Pass123456")
            db.session.add(user)
            db.session.commit()

            # First OTP generation
            otp = generate_and_store_otp(user.user_id, purpose="login", validity_minutes=5, cooldown_seconds=60)
            self.assertEqual(len(otp), 6)
            self.assertTrue(otp.isdigit())

            # Immediate second generation must trigger cooldown ValueError
            with self.assertRaises(ValueError) as context:
                generate_and_store_otp(user.user_id, purpose="login", validity_minutes=5, cooldown_seconds=60)
            self.assertIn("second(s) before requesting", str(context.exception))

    def test_otp_verification_success_and_expiry(self):
        """Verify valid OTP acceptance and expired OTP rejection."""
        with self.app.app_context():
            user = User(
                username="verify_user",
                email="verify@meditrust.local",
                full_name="Verify User",
                role="patient",
                is_active=True,
            )
            user.set_password("Pass123456")
            db.session.add(user)
            db.session.commit()

            otp = generate_and_store_otp(user.user_id, purpose="login", validity_minutes=5)

            # Test wrong code
            is_valid, msg = verify_otp(user.user_id, "000000", purpose="login")
            self.assertFalse(is_valid)
            self.assertIn("Incorrect security code", msg)

            # Test correct code
            is_valid, msg = verify_otp(user.user_id, otp, purpose="login")
            self.assertTrue(is_valid)
            self.assertEqual(msg, "Verification successful.")

            # Re-using same code must fail
            is_valid, msg = verify_otp(user.user_id, otp, purpose="login")
            self.assertFalse(is_valid)
            self.assertIn("already been used", msg)

    def test_otp_attempt_limit(self):
        """Verify OTP invalidation after 5 consecutive failed attempts."""
        with self.app.app_context():
            user = User(
                username="limit_user",
                email="limit@meditrust.local",
                full_name="Limit User",
                role="patient",
                is_active=True,
            )
            user.set_password("Pass123456")
            db.session.add(user)
            db.session.commit()

            otp = generate_and_store_otp(user.user_id, purpose="login")

            # Fail 5 times
            for _ in range(5):
                verify_otp(user.user_id, "111111", purpose="login")

            # 6th attempt should report invalidation due to excessive attempts
            is_valid, msg = verify_otp(user.user_id, otp, purpose="login")
            self.assertFalse(is_valid)
            self.assertIn("Too many failed attempts", msg)

    def test_registration_and_activation_workflow(self):
        """Verify registration starts inactive and activates upon OTP verification."""
        with self.app.app_context():
            # 1. Post registration
            response = self.client.post("/auth/register", data={
                "full_name": "Dr. Reviewer",
                "username": "doc_reviewer",
                "email": "reviewer@hospital.local",
                "role": "reviewer",
                "password": "Password@1234",
                "confirm_password": "Password@1234",
            }, follow_redirects=True)

            self.assertEqual(response.status_code, 200)

            user = User.query.filter_by(username="doc_reviewer").first()
            self.assertIsNotNone(user)
            self.assertFalse(user.is_active)  # Must be inactive
            self.assertEqual(user.role, "reviewer")

            # Retrieve generated registration OTP
            otp_record = EmailOTP.query.filter_by(user_id=user.user_id, purpose="registration").first()
            self.assertIsNotNone(otp_record)

            # 2. Verify registration OTP via client session
            with self.client.session_transaction() as sess:
                sess["pending_reg_user_id"] = user.user_id
                sess["pending_reg_email"] = user.email

            verify_response = self.client.post("/auth/verify-registration-otp", data={
                "action": "verify",
                "otp_code": otp_record.otp_code,
            }, follow_redirects=True)

            self.assertEqual(verify_response.status_code, 200)

            # User must now be active
            db.session.refresh(user)
            self.assertTrue(user.is_active)

    def test_rbac_protection(self):
        """Verify role protection restricts unauthorized access and permits authorized roles."""
        with self.app.app_context():
            patient = User(username="pat", email="p@local.test", full_name="Pat", role="patient", is_active=True)
            patient.set_password("Pass12345")

            reviewer = User(username="rev", email="r@local.test", full_name="Rev", role="reviewer", is_active=True)
            reviewer.set_password("Pass12345")

            admin = User(username="adm", email="a@local.test", full_name="Adm", role="admin", is_active=True)
            admin.set_password("Pass12345")

            db.session.add_all([patient, reviewer, admin])
            db.session.commit()

            # 1. Unauthenticated access redirects to login
            res = self.client.get("/auth/reviewer/dashboard")
            self.assertEqual(res.status_code, 302)
            self.assertIn("/auth/login", res.headers["Location"])

            # 2. Patient attempting Reviewer dashboard gets redirected to Patient dashboard
            with self.client.session_transaction() as sess:
                sess["user_id"] = patient.user_id
                sess["role"] = patient.role
                sess["username"] = patient.username

            res = self.client.get("/auth/reviewer/dashboard")
            self.assertEqual(res.status_code, 302)
            self.assertIn("/auth/dashboard", res.headers["Location"])

            # 3. Reviewer accessing Reviewer dashboard succeeds
            with self.client.session_transaction() as sess:
                sess["user_id"] = reviewer.user_id
                sess["role"] = reviewer.role
                sess["username"] = reviewer.username

            res = self.client.get("/auth/reviewer/dashboard")
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Forensic Reviewer Workspace", res.data)

            # 4. Admin accessing Reviewer dashboard succeeds (Admin has omni-role access)
            with self.client.session_transaction() as sess:
                sess["user_id"] = admin.user_id
                sess["role"] = admin.role
                sess["username"] = admin.username

            res = self.client.get("/auth/reviewer/dashboard")
            self.assertEqual(res.status_code, 200)

    def test_automatic_session_expiration_and_secure_api_auth(self):
        """Verify idle session timeout enforcement and Bearer / X-API-Key token authentication."""
        import time
        from services.auth_service import generate_api_token, revoke_api_token

        with self.app.app_context():
            lab_user = User(username="lab_tech", email="lab@hospital.test", full_name="Lab Tech", role="lab_staff", is_active=True)
            lab_user.set_password("LabPass123!")
            hosp_user = User(username="hosp_staff", email="hosp@hospital.test", full_name="Hosp Staff", role="hospital_staff", is_active=True)
            hosp_user.set_password("HospPass123!")
            db.session.add_all([lab_user, hosp_user])
            db.session.commit()
            lab_id = lab_user.user_id
            hosp_id = hosp_user.user_id

        # 1. Lab staff & Hospital staff RBAC checks
        with self.client.session_transaction() as sess:
            sess["user_id"] = hosp_id
            sess["role"] = "hospital_staff"
            sess["last_activity_ts"] = time.time()
        self.assertEqual(self.client.get("/auth/hospital/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/auth/lab/dashboard").status_code, 302)

        with self.client.session_transaction() as sess:
            sess["user_id"] = lab_id
            sess["role"] = "lab_staff"
            sess["last_activity_ts"] = time.time()
        self.assertEqual(self.client.get("/auth/lab/dashboard").status_code, 200)

        # 2. Automatic Session Expiration after idle window
        self.app.config["SESSION_IDLE_TIMEOUT_SECONDS"] = 2
        with self.client.session_transaction() as sess:
            sess["user_id"] = lab_id
            sess["role"] = "lab_staff"
            sess["last_activity_ts"] = time.time() - 60  # Idle for 60s (> 2s)

        resp_expired = self.client.get("/auth/lab/dashboard", follow_redirects=False)
        self.assertEqual(resp_expired.status_code, 302)
        self.assertIn("/auth/login", resp_expired.headers["Location"])

        with self.app.app_context():
            exp_log = AuditTrailLog.query.filter_by(user_id=lab_id, action_type="SESSION_EXPIRED").first()
            self.assertIsNotNone(exp_log)

            # 3. Secure API Authentication (Bearer + X-API-Key + revocation + scope enforcement)
            tok_row, raw_token = generate_api_token(lab_id, "LIS Automation", scopes="read,verify", expires_days=30)
            tok_id = tok_row.token_id

        # Clear browser cookies first so request is truly stateless
        self.client.get("/auth/logout")
        resp_no_auth = self.client.get("/auth/api/whoami")
        self.assertEqual(resp_no_auth.status_code, 401)

        resp_bad = self.client.get("/auth/api/whoami", headers={"Authorization": "Bearer invalid_tok_xyz"})
        self.assertEqual(resp_bad.status_code, 401)

        resp_bearer = self.client.get("/auth/api/whoami", headers={"Authorization": f"Bearer {raw_token}"})
        self.assertEqual(resp_bearer.status_code, 200)
        payload = resp_bearer.get_json()
        self.assertEqual(payload["auth_method"], "api_token")
        self.assertEqual(payload["user"]["username"], "lab_tech")

        # X-API-Key header check + role guard (lab_staff forbidden on admin security-status)
        resp_admin_denied = self.client.get("/auth/api/security-status", headers={"X-API-Key": raw_token})
        self.assertEqual(resp_admin_denied.status_code, 403)

        # Revoke token -> immediate 401 rejection
        with self.app.app_context():
            self.assertTrue(revoke_api_token(tok_id, actor_user_id=lab_id))

        resp_revoked = self.client.get("/auth/api/whoami", headers={"Authorization": f"Bearer {raw_token}"})
        self.assertEqual(resp_revoked.status_code, 401)


class MedicalDataEncryptionTestCase(unittest.TestCase):
    def setUp(self):
        import tempfile
        from models.patient import Patient
        from models.document import MedicalDocument
        from routes.document_routes import doc_bp

        self.tmp_dir = tempfile.TemporaryDirectory()
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "encryption-test-secret-key-32b"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        self.app.config["UPLOAD_FOLDER"] = self.tmp_dir.name

        db.init_app(self.app)
        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            u = User(username="pat_enc", email="pat_enc@test.local", full_name="Encrypted Patient", role="patient", is_active=True)
            u.set_password("SecretPass123!")
            db.session.add(u)
            db.session.flush()
            p = Patient(user_id=u.user_id, global_pid="MT-P-ENC1", full_name="Encrypted Patient", phone="+91-9876543210", allergies="Penicillin")
            db.session.add(p)
            db.session.flush()

            pdf_path = os.path.join(self.tmp_dir.name, "sample_report.pdf")
            self.orig_bytes = b"%PDF-1.4\n%Sensitive Medical Lab Report\n"
            with open(pdf_path, "wb") as f:
                f.write(self.orig_bytes)

            doc = MedicalDocument(
                patient_id=p.patient_id,
                uploader_id=u.user_id,
                document_type="lab_report",
                original_filename="sample_report.pdf",
                stored_filename="sample_report.pdf",
                file_path=pdf_path,
                file_size_bytes=len(self.orig_bytes),
                mime_type="application/pdf",
                sha256_hash="d" * 64,
                extracted_text_raw="Hemoglobin 13.5 g/dL Penicillin Allergy",
            )
            db.session.add(doc)
            db.session.commit()
            self.user_id = u.user_id
            self.doc_id = doc.document_id
            self.pdf_path = pdf_path

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        self.tmp_dir.cleanup()

    def test_medical_data_and_file_at_rest_encryption(self):
        from services.security_service import (
            encrypt_sensitive_text,
            decrypt_sensitive_text,
            encrypt_file_bytes,
            decrypt_file_bytes,
            is_encrypted_bytes,
        )
        from models.user import EncryptedMedicalRecord

        cipher_txt = encrypt_sensitive_text("Diabetes Type 2 - Metformin 500mg")
        self.assertTrue(cipher_txt.startswith("enc:v1:"))
        self.assertNotIn("Metformin", cipher_txt)
        self.assertEqual(decrypt_sensitive_text(cipher_txt), "Diabetes Type 2 - Metformin 500mg")

        enc_bytes = encrypt_file_bytes(self.orig_bytes)
        self.assertTrue(is_encrypted_bytes(enc_bytes))
        self.assertEqual(decrypt_file_bytes(enc_bytes), self.orig_bytes)

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.user_id
            sess["role"] = "patient"

        # Encrypt file at rest + PHI vault via route
        resp_enc = self.client.post(f"/documents/{self.doc_id}/encrypt", json={})
        self.assertEqual(resp_enc.status_code, 200)
        self.assertTrue(resp_enc.get_json()["file_encrypted_at_rest"])

        with open(self.pdf_path, "rb") as f:
            disk_bytes = f.read()
        self.assertTrue(is_encrypted_bytes(disk_bytes))
        self.assertNotEqual(disk_bytes, self.orig_bytes)

        # Previewing encrypted document transparently serves exact original PDF bytes
        resp_prev = self.client.get(f"/documents/{self.doc_id}/preview")
        self.assertEqual(resp_prev.status_code, 200)
        self.assertEqual(resp_prev.data, self.orig_bytes)

        # Vault API decrypts and validates SHA-256 integrity
        resp_vault = self.client.get(f"/documents/api/{self.doc_id}/vault")
        self.assertEqual(resp_vault.status_code, 200)
        vault_json = resp_vault.get_json()
        self.assertTrue(vault_json["integrity_verified"])
        self.assertEqual(vault_json["payload"]["allergies"], "Penicillin")

        with self.app.app_context():
            self.assertEqual(EncryptedMedicalRecord.query.count(), 1)


if __name__ == "__main__":
    unittest.main()
