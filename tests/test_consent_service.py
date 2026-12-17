import os
import sys
import unittest
import uuid
from datetime import datetime, timezone, timedelta

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.consent import PatientConsentDirective, ConsentAccessLog
from models.clinical_nlp import ClinicalNLPEntity
from models.fhir_interop import FHIRExportLog
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.consent_routes import consent_bp
from services.consent_service import consent_service


class TestConsentService(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["WTF_CSRF_ENABLED"] = False
        self.app.config["SECRET_KEY"] = "test-consent-secret"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)
        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(consent_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()
        self.app_context = self.app.app_context()
        self.app_context.push()
        db.create_all()

        # Seed admin user
        self.admin_user = User.query.filter_by(username="admin_test_cons").first()
        if not self.admin_user:
            self.admin_user = User(
                username="admin_test_cons",
                email="admin_cons@example.com",
                full_name="Admin Cons Tester",
                role="admin",
                is_active=True,
            )
            self.admin_user.set_password("Admin@12345")
            db.session.add(self.admin_user)

        # Seed patient user
        self.patient_user = User.query.filter_by(username="patient_test_cons").first()
        if not self.patient_user:
            self.patient_user = User(
                username="patient_test_cons",
                email="patient_cons@example.com",
                full_name="Patient Cons Tester",
                role="patient",
                is_active=True,
            )
            self.patient_user.set_password("Patient@12345")
            db.session.add(self.patient_user)

        db.session.commit()

        # Seed patient
        self.patient = Patient.query.filter_by(user_id=self.patient_user.user_id).first()
        if not self.patient:
            self.patient = Patient(
                user_id=self.patient_user.user_id,
                global_pid="PID-TEST-CONS-01",
                full_name="Patient Cons Tester",
                gender="Female",
                phone="9876543213",
            )
            db.session.add(self.patient)
            db.session.commit()

        # Seed test documents
        self.doc1 = MedicalDocument(
            patient_id=self.patient.patient_id,
            uploader_id=self.admin_user.user_id,
            document_type="lab_report",
            original_filename="consent_doc1.pdf",
            stored_filename=f"consent_doc1_{uuid.uuid4().hex[:8]}.pdf",
            file_path="uploads/consent_doc1.pdf",
            file_size_bytes=1024,
            mime_type="application/pdf",
            sha256_hash="1" * 64,
            extracted_text_raw="Glucose: 95 mg/dL",
        )
        self.doc2 = MedicalDocument(
            patient_id=self.patient.patient_id,
            uploader_id=self.admin_user.user_id,
            document_type="lab_report",
            original_filename="consent_doc2.pdf",
            stored_filename=f"consent_doc2_{uuid.uuid4().hex[:8]}.pdf",
            file_path="uploads/consent_doc2.pdf",
            file_size_bytes=1024,
            mime_type="application/pdf",
            sha256_hash="2" * 64,
            extracted_text_raw="Hemoglobin: 14 g/dL",
        )
        db.session.add_all([self.doc1, self.doc2])
        db.session.commit()

    def test_01_create_consent_directive(self):
        """Test creation of consent directive, cryptographic token, and expiry date."""
        directive = consent_service.create_consent_directive(
            patient_id=self.patient.patient_id,
            requester_entity="Star Health Insurance",
            purpose="INSURANCE_CLAIM_ADJUDICATION",
            document_ids="ALL",
            duration_days=14,
        )
        self.assertIsNotNone(directive.consent_id)
        self.assertTrue(directive.access_token.startswith("meditrust_tok_"))
        self.assertEqual(directive.status, "ACTIVE")
        self.assertTrue(directive.is_valid())

    def test_02_validate_token_access_granted(self):
        """Test that a valid token allows access and creates access audit logs."""
        directive = consent_service.create_consent_directive(
            patient_id=self.patient.patient_id,
            requester_entity="Apollo Clinic",
            purpose="SECOND_OPINION",
            document_ids="ALL",
            duration_days=7,
        )

        val = consent_service.validate_token_access(
            access_token=directive.access_token,
            document_id=self.doc1.document_id,
            action="VIEW",
        )
        self.assertTrue(val["allowed"])
        self.assertEqual(val["patient_id"], self.patient.patient_id)

        # Check access log recorded
        log = ConsentAccessLog.query.filter_by(consent_id=directive.consent_id).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.action, "VIEW")

    def test_03_expired_token_lockout(self):
        """Test that an expired token immediately locks out access."""
        past_start = datetime.now(timezone.utc) - timedelta(days=10)
        past_end = datetime.now(timezone.utc) - timedelta(days=3)

        directive = PatientConsentDirective(
            patient_id=self.patient.patient_id,
            requester_entity="Old Insurance Co",
            purpose="CLAIM",
            document_ids="ALL",
            access_token=PatientConsentDirective.generate_token(),
            status="ACTIVE",
            valid_from=past_start,
            valid_until=past_end,
        )
        db.session.add(directive)
        db.session.commit()

        val = consent_service.validate_token_access(
            access_token=directive.access_token,
            document_id=self.doc1.document_id,
        )
        self.assertFalse(val["allowed"])
        self.assertEqual(directive.status, "EXPIRED")

    def test_04_revocation_instant_lockout(self):
        """Test that patient revoking consent instantly revokes tokenized access."""
        directive = consent_service.create_consent_directive(
            patient_id=self.patient.patient_id,
            requester_entity="Revocable Health",
            purpose="TREATMENT",
            duration_days=7,
        )
        self.assertTrue(directive.is_valid())

        # Revoke
        success = consent_service.revoke_consent(directive.consent_id, patient_id=self.patient.patient_id)
        self.assertTrue(success)

        val = consent_service.validate_token_access(
            access_token=directive.access_token,
            document_id=self.doc1.document_id,
        )
        self.assertFalse(val["allowed"])
        self.assertIn("revoked", val["reason"].lower())

    def test_05_document_scope_restriction(self):
        """Test granular document scoping (only permitted doc IDs allowed)."""
        directive = consent_service.create_consent_directive(
            patient_id=self.patient.patient_id,
            requester_entity="Specific Specialist",
            purpose="SECOND_OPINION",
            document_ids=str(self.doc1.document_id),  # Only doc1 permitted
            duration_days=7,
        )

        # Access doc1 -> Allowed
        val1 = consent_service.validate_token_access(
            access_token=directive.access_token,
            document_id=self.doc1.document_id,
        )
        self.assertTrue(val1["allowed"])

        # Access doc2 -> Blocked
        val2 = consent_service.validate_token_access(
            access_token=directive.access_token,
            document_id=self.doc2.document_id,
        )
        self.assertFalse(val2["allowed"])
        self.assertIn("does not permit access", val2["reason"])

    def test_06_tokenized_gateway_routes(self):
        """Test public tokenized gateway view and FHIR export endpoints."""
        directive = consent_service.create_consent_directive(
            patient_id=self.patient.patient_id,
            requester_entity="External Auditor",
            purpose="INSURANCE_CLAIM_ADJUDICATION",
            document_ids="ALL",
            duration_days=7,
        )

        # 1. Gateway view HTML
        resp_view = self.client.get(f"/consent/gateway/view/{directive.access_token}/{self.doc1.document_id}")
        self.assertEqual(resp_view.status_code, 200)
        self.assertIn(b"Token Verified", resp_view.data)

        # 2. Gateway FHIR export JSON
        resp_fhir = self.client.get(f"/consent/gateway/fhir/{directive.access_token}/{self.doc1.document_id}")
        self.assertEqual(resp_fhir.status_code, 200)
        self.assertIn("application/fhir+json", resp_fhir.content_type)
        data = resp_fhir.get_json()
        self.assertEqual(data["resourceType"], "Bundle")

        # 3. Bad token -> 403 Forbidden
        resp_bad = self.client.get(f"/consent/gateway/view/invalid_fake_token/{self.doc1.document_id}")
        self.assertEqual(resp_bad.status_code, 403)

    def test_08_gateway_download_with_revocation(self):
        """Test tokenized secure document download and immediate denial after patient revocation."""
        import os
        import tempfile
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(b"%PDF-1.4 Shared Medical Record")
            tmp_path = tmp.name

        try:
            self.doc1.file_path = tmp_path
            db.session.commit()

            directive = consent_service.create_consent_directive(
                patient_id=self.patient.patient_id,
                requester_entity="Dr. Partner Clinic",
                purpose="CONSULTATION",
                document_ids=str(self.doc1.document_id),
                duration_days=5,
            )

            resp_dl = self.client.get(f"/consent/gateway/download/{directive.access_token}/{self.doc1.document_id}")
            self.assertEqual(resp_dl.status_code, 200)
            self.assertIn(b"%PDF-1.4 Shared Medical Record", resp_dl.data)
            resp_dl.close()

            # Revoke access immediately
            consent_service.revoke_consent(directive.consent_id, patient_id=self.patient.patient_id)
            resp_revoked = self.client.get(f"/consent/gateway/download/{directive.access_token}/{self.doc1.document_id}")
            self.assertEqual(resp_revoked.status_code, 403)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_07_portal_routes_and_rbac(self):
        """Test patient consent portal and creation form endpoints."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_user.user_id
            sess["role"] = "patient"

        # Portal view
        resp_portal = self.client.get("/consent/portal")
        self.assertEqual(resp_portal.status_code, 200)
        self.assertIn(b"Patient Consent Directive Portal", resp_portal.data)

        # Create directive form POST
        resp_create = self.client.post("/consent/create", json={
            "patient_id": self.patient.patient_id,
            "requester_entity": "Religare Health",
            "purpose": "INSURANCE_CLAIM_ADJUDICATION",
            "document_ids": "ALL",
            "duration_days": 14,
        })
        self.assertEqual(resp_create.status_code, 200)
        data = resp_create.get_json()
        self.assertTrue(data["success"])
        self.assertTrue(data["directive"]["access_token"].startswith("meditrust_tok_"))

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()


if __name__ == "__main__":
    unittest.main()
