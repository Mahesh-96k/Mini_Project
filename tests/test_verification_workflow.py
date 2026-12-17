import os
import sys
import unittest
from datetime import datetime, timedelta, date

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask, session
from core.extensions import db
from models.user import User, EmailOTP, LoginActivity, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, DuplicateRecord, TamperRecord, VerificationCase
from models.notification import Notification

from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from routes.verification_routes import verify_bp

from services.verification_service import (
    submit_verification_decision,
    get_case_queue,
    get_verification_history,
    get_audit_logs,
    create_notification,
    get_user_notifications,
    mark_notification_read,
    mark_all_notifications_read,
    get_unread_notification_count,
)
from services.auth_service import generate_and_store_otp, verify_otp


class VerificationWorkflowTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "verify-secret-key-67890"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(dup_bp)
        self.app.register_blueprint(tamper_bp)
        self.app.register_blueprint(verify_bp)

        @self.app.route("/")
        @self.app.route("/home")
        def home():
            return "Home"

        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed users
            self.admin = User(
                username="admin_user",
                email="admin@meditrust.org",
                role="admin",
                full_name="System Admin",
                is_active=True,
            )
            self.admin.set_password("AdminPass123#")

            self.reviewer = User(
                username="dr_reviewer",
                email="reviewer@meditrust.org",
                role="reviewer",
                full_name="Dr. Reviewer MD",
                is_active=True,
            )
            self.reviewer.set_password("ReviewerPass123#")

            self.patient_user = User(
                username="patient_raj",
                email="patient.raj@example.com",
                role="patient",
                full_name="Rajesh Kumar",
                is_active=True,
            )
            self.patient_user.set_password("PatientPass123#")

            db.session.add_all([self.admin, self.reviewer, self.patient_user])
            db.session.commit()

            # Seed patient record
            self.patient = Patient(
                user_id=self.patient_user.user_id,
                global_pid="PID-TEST-0001",
                full_name="Rajesh Kumar",
                date_of_birth=date(1985, 5, 12),
                gender="Male",
                blood_group="O+",
            )
            db.session.add(self.patient)
            db.session.commit()

            # Seed sample medical document
            self.doc = MedicalDocument(
                patient_id=self.patient.patient_id,
                uploader_id=self.patient_user.user_id,
                document_type="lab_report",
                original_filename="blood_glucose_lab_report.pdf",
                stored_filename="test_stored_report_001.pdf",
                file_path="test_uploads_tmp/dummy.pdf",
                file_size_bytes=45000,
                mime_type="application/pdf",
                sha256_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
                verification_status="pending",
                upload_status="uploaded",
                processing_status="extracted",
                tamper_risk_level="medium",
                tamper_risk_score=35.0,
            )
            db.session.add(self.doc)
            db.session.commit()

            self.doc_id = self.doc.document_id
            self.patient_record_id = self.patient.patient_id
            self.admin_id = self.admin.user_id
            self.reviewer_id = self.reviewer.user_id
            self.patient_id = self.patient_user.user_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -----------------------------------------------------------------
    # Test 1: Verify Decision Workflow ('pending' -> 'verified')
    # -----------------------------------------------------------------
    def test_01_verify_decision_transition(self):
        with self.app.app_context():
            res = submit_verification_decision(
                document_id=self.doc_id,
                reviewer_id=self.reviewer_id,
                decision="verified",
                notes="Lab values verified against clinical benchmarks. No signs of forgery.",
                client_ip="192.168.1.50",
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["decision"], "verified")
            self.assertEqual(res["previous_status"], "pending")

            doc = MedicalDocument.query.get(self.doc_id)
            self.assertEqual(doc.verification_status, "verified")
            self.assertEqual(doc.verified_by, self.reviewer_id)
            self.assertIsNotNone(doc.verified_at)
            self.assertIn("verified against clinical benchmarks", doc.reviewer_notes)
            self.assertIsNone(doc.rejection_reason)

            # Check VerificationCase table
            cases = VerificationCase.query.filter_by(document_id=self.doc_id).all()
            self.assertEqual(len(cases), 1)
            self.assertEqual(cases[0].decision, "verified")
            self.assertEqual(cases[0].reviewer_id, self.reviewer_id)

            # Check AuditTrailLog
            audit = AuditTrailLog.query.filter_by(action_type="DOCUMENT_VERIFICATION").first()
            self.assertIsNotNone(audit)
            self.assertEqual(audit.user_id, self.reviewer_id)
            self.assertIn("status changed from 'pending' to 'verified'", audit.details)

            # Check Notification sent to uploader
            notif = Notification.query.filter_by(user_id=self.patient_id).first()
            self.assertIsNotNone(notif)
            self.assertEqual(notif.category, "verification_decision")
            self.assertIn("successfully verified", notif.message)
            self.assertFalse(notif.is_read)

    # -----------------------------------------------------------------
    # Test 2: Reject Decision Requires Mandatory Reason
    # -----------------------------------------------------------------
    def test_02_rejection_requires_mandatory_reason(self):
        with self.app.app_context():
            # 1. Missing reason should raise ValueError
            with self.assertRaises(ValueError) as ctx:
                submit_verification_decision(
                    document_id=self.doc_id,
                    reviewer_id=self.reviewer_id,
                    decision="rejected",
                    notes="Looks suspicious",
                    rejection_reason="",
                )
            self.assertIn("rejection reason is mandatory", str(ctx.exception))

            # 2. Invalid decision should raise ValueError
            with self.assertRaises(ValueError) as ctx:
                submit_verification_decision(
                    document_id=self.doc_id,
                    reviewer_id=self.reviewer_id,
                    decision="unknown_status",
                )
            self.assertIn("Invalid verification decision", str(ctx.exception))

            # 3. Successful rejection with clear justification
            res = submit_verification_decision(
                document_id=self.doc_id,
                reviewer_id=self.reviewer_id,
                decision="rejected",
                notes="Font inconsistency detected on glucose values.",
                rejection_reason="Unauthorised digital font alteration on hemoglobin metric.",
            )
            self.assertTrue(res["success"])

            doc = MedicalDocument.query.get(self.doc_id)
            self.assertEqual(doc.verification_status, "rejected")
            self.assertEqual(doc.rejection_reason, "Unauthorised digital font alteration on hemoglobin metric.")

            # Check Notification sent to uploader with rejection reason
            notif = Notification.query.filter_by(user_id=self.patient_id, category="verification_decision").first()
            self.assertIsNotNone(notif)
            self.assertIn("marked as Rejected", notif.message)
            self.assertIn("Unauthorised digital font alteration", notif.message)

    # -----------------------------------------------------------------
    # Test 3: Case Queue Filtering and Pagination
    # -----------------------------------------------------------------
    def test_03_case_queue_filtering_and_pagination(self):
        with self.app.app_context():
            # Create additional documents with varied status and risk
            doc2 = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.patient_id,
                original_filename="cardiac_panel.pdf",
                stored_filename="cardiac_002.pdf",
                file_path="test_uploads_tmp/cardiac.pdf",
                file_size_bytes=50000,
                mime_type="application/pdf",
                sha256_hash="hash00223344",
                verification_status="verified",
                tamper_risk_level="low",
                tamper_risk_score=5.0,
            )
            doc3 = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.patient_id,
                original_filename="tampered_thyroid.pdf",
                stored_filename="thyroid_003.pdf",
                file_path="test_uploads_tmp/thyroid.pdf",
                file_size_bytes=60000,
                mime_type="application/pdf",
                sha256_hash="hash00334455",
                verification_status="pending",
                tamper_risk_level="high",
                tamper_risk_score=78.0,
            )
            db.session.add_all([doc2, doc3])
            db.session.commit()

            # Filter by status: pending
            pending_cases = get_case_queue(status="pending")
            self.assertEqual(pending_cases.total, 2)  # self.doc and doc3

            # Filter by status: verified
            verified_cases = get_case_queue(status="verified")
            self.assertEqual(verified_cases.total, 1)  # doc2

            # Filter by risk_level: high
            high_risk_cases = get_case_queue(risk_level="high")
            self.assertEqual(high_risk_cases.total, 1)
            self.assertEqual(high_risk_cases.items[0].original_filename, "tampered_thyroid.pdf")

            # Keyword search
            search_res = get_case_queue(search="cardiac")
            self.assertEqual(search_res.total, 1)
            self.assertEqual(search_res.items[0].original_filename, "cardiac_panel.pdf")

    # -----------------------------------------------------------------
    # Test 4: Verification History Tracking
    # -----------------------------------------------------------------
    def test_04_verification_history(self):
        with self.app.app_context():
            # Submit initial review
            submit_verification_decision(
                document_id=self.doc_id,
                reviewer_id=self.reviewer_id,
                decision="rejected",
                rejection_reason="Missing physician digital signature.",
            )
            # Submit follow-up re-review (e.g. after clarification)
            submit_verification_decision(
                document_id=self.doc_id,
                reviewer_id=self.admin_id,
                decision="verified",
                notes="Signature confirmed directly with Dr. Sharma.",
            )

            history = get_verification_history(document_id=self.doc_id)
            self.assertEqual(history.total, 2)
            # Newest first
            self.assertEqual(history.items[0].decision, "verified")
            self.assertEqual(history.items[0].reviewer_id, self.admin_id)
            self.assertEqual(history.items[1].decision, "rejected")
            self.assertEqual(history.items[1].reviewer_id, self.reviewer_id)

    # -----------------------------------------------------------------
    # Test 5: Audit Trail Explorer & Filtering
    # -----------------------------------------------------------------
    def test_05_audit_trail_filtering(self):
        with self.app.app_context():
            log_a = AuditTrailLog(
                user_id=self.reviewer_id,
                action_type="DOCUMENT_VERIFICATION",
                details="Review completed for doc #101.",
                ip_address="10.0.0.1",
            )
            log_b = AuditTrailLog(
                user_id=self.patient_id,
                action_type="DOCUMENT_UPLOAD",
                details="Uploaded CBC report.",
                ip_address="10.0.0.2",
            )
            db.session.add_all([log_a, log_b])
            db.session.commit()

            # Filter by action_type
            res = get_audit_logs(action_type="DOCUMENT_VERIFICATION")
            self.assertEqual(res.total, 1)
            self.assertEqual(res.items[0].user_id, self.reviewer_id)

            # Filter by keyword
            res_kw = get_audit_logs(keyword="CBC report")
            self.assertEqual(res_kw.total, 1)
            self.assertEqual(res_kw.items[0].user_id, self.patient_id)

    # -----------------------------------------------------------------
    # Test 6: Notification Lifecycle (Create, Read, Mark All Read)
    # -----------------------------------------------------------------
    def test_06_notification_lifecycle(self):
        with self.app.app_context():
            n1 = create_notification(
                user_id=self.patient_id,
                title="Processing Finished",
                message="Report processed successfully.",
                category="processing_complete",
                link_url="/documents/1",
            )
            n2 = create_notification(
                user_id=self.patient_id,
                title="Duplicate Flag",
                message="High similarity with another file.",
                category="duplicate_found",
            )

            self.assertEqual(get_unread_notification_count(self.patient_id), 2)

            # Mark single read
            ok = mark_notification_read(n1.notif_id, user_id=self.patient_id)
            self.assertTrue(ok)
            self.assertEqual(get_unread_notification_count(self.patient_id), 1)

            # Mark all read
            mark_all_notifications_read(self.patient_id)
            self.assertEqual(get_unread_notification_count(self.patient_id), 0)

    # -----------------------------------------------------------------
    # Test 7: RBAC Access Controls on Cases Blueprint
    # -----------------------------------------------------------------
    def test_07_rbac_enforcement_on_cases(self):
        # 1. Unauthenticated request to /cases -> redirects to login
        res = self.client.get("/cases")
        self.assertEqual(res.status_code, 302)
        self.assertIn("/auth/login", res.headers["Location"])

        # 2. Patient attempting to access /cases -> access denied redirect
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_id
            sess["username"] = "patient_raj"
            sess["role"] = "patient"

        res_patient = self.client.get("/cases")
        self.assertEqual(res_patient.status_code, 302)

        # 3. Reviewer accessing /cases -> HTTP 200
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["username"] = "dr_reviewer"
            sess["role"] = "reviewer"

        res_reviewer = self.client.get("/cases")
        self.assertEqual(res_reviewer.status_code, 200)
        self.assertIn(b"Case Management", res_reviewer.data)

        # 4. Reviewer submits decision via POST
        post_data = {
            "decision": "verified",
            "reviewer_notes": "Reviewed and fully approved.",
        }
        res_post = self.client.post(f"/cases/{self.doc_id}/decide", data=post_data, follow_redirects=True)
        self.assertEqual(res_post.status_code, 200)
        self.assertIn(b"recorded successfully", res_post.data)

    # -----------------------------------------------------------------
    # Test 8: Forgot-Password & Reset Password with Email OTP Flow
    # -----------------------------------------------------------------
    def test_08_forgot_password_and_reset_flow(self):
        with self.app.app_context():
            # 1. Generate password reset OTP
            otp_code = generate_and_store_otp(self.patient_id, purpose="password_reset")
            self.assertEqual(len(otp_code), 6)

            # 2. Invalid OTP fails verification
            valid, msg = verify_otp(self.patient_id, "999999", purpose="password_reset")
            self.assertFalse(valid)

            # 3. Valid OTP succeeds
            valid, msg = verify_otp(self.patient_id, otp_code, purpose="password_reset")
            self.assertTrue(valid)

            # 4. Update password
            user = User.query.get(self.patient_id)
            user.set_password("NewSecurePassword2026#")
            db.session.commit()

            # 5. Verify user can check new password
            self.assertTrue(user.check_password("NewSecurePassword2026#"))
            self.assertFalse(user.check_password("PatientPass123#"))

    # -----------------------------------------------------------------
    # Test 9: Login Activity and Failed Logins Views (Admin Protected)
    # -----------------------------------------------------------------
    def test_09_login_activity_and_failed_logins_views(self):
        with self.app.app_context():
            # Record dummy activities
            act1 = LoginActivity(
                user_id=self.patient_id,
                username_attempted="patient_raj",
                status="success",
                ip_address="192.168.1.10",
            )
            act2 = LoginActivity(
                user_id=self.patient_id,
                username_attempted="patient_raj",
                status="failed_password",
                ip_address="192.168.1.10",
            )
            act3 = LoginActivity(
                username_attempted="attacker_bot",
                status="locked_out",
                ip_address="203.0.113.45",
            )
            db.session.add_all([act1, act2, act3])
            db.session.commit()

        # 1. Patient forbidden from admin login security views
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_id
            sess["username"] = "patient_raj"
            sess["role"] = "patient"

        res_denied = self.client.get("/auth/login-activity")
        self.assertEqual(res_denied.status_code, 302)

        # 2. Admin allowed access to /auth/login-activity
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "admin_user"
            sess["role"] = "admin"

        res_act = self.client.get("/auth/login-activity")
        self.assertEqual(res_act.status_code, 200)
        self.assertIn(b"User Authentication", res_act.data)
        self.assertIn(b"attacker_bot", res_act.data)

        # 3. Admin allowed access to /auth/failed-logins
        res_fail = self.client.get("/auth/failed-logins")
        self.assertEqual(res_fail.status_code, 200)
        self.assertIn(b"Failed Authentication", res_fail.data)
        self.assertIn(b"attacker_bot", res_fail.data)

    # -----------------------------------------------------------------
    # Test 10: 15-Point Automated Medical Report Verification Suite
    # -----------------------------------------------------------------
    def test_10_comprehensive_15_point_verification(self):
        from services.verification_service import run_comprehensive_report_verification
        import tempfile, hashlib

        with self.app.app_context():
            # Create a real temporary file so disk SHA-256 integrity passes
            content = b"%PDF-1.4\nDummy verified medical report content"
            sha = hashlib.sha256(content).hexdigest()
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                tf.write(content)
                temp_path = tf.name

            try:
                doc = MedicalDocument.query.get(self.doc_id)
                doc.file_path = temp_path
                doc.sha256_hash = sha
                doc.tamper_risk_level = "low"
                doc.tamper_risk_score = 0.0

                db.session.add_all([
                    ExtractedField(document_id=doc.document_id, field_category="patient", field_name="patient_name", field_label="Patient Name", extracted_value="Rajesh Kumar", confidence=0.95),
                    ExtractedField(document_id=doc.document_id, field_category="patient", field_name="patient_id", field_label="Patient ID", extracted_value="PID-TEST-0001", confidence=0.95),
                    ExtractedField(document_id=doc.document_id, field_category="doctor", field_name="doctor_name", field_label="Doctor Name", extracted_value="Dr. Arvind Rao", confidence=0.95),
                    ExtractedField(document_id=doc.document_id, field_category="hospital", field_name="hospital_name", field_label="Hospital", extracted_value="Apex Diagnostic Center", confidence=0.92),
                    ExtractedField(document_id=doc.document_id, field_category="hospital", field_name="lab_name", field_label="Lab", extracted_value="Apex Diagnostic Center", confidence=0.92),
                    ExtractedField(document_id=doc.document_id, field_category="date", field_name="report_date", field_label="Report Date", extracted_value="2026-11-20", confidence=0.95),
                    ExtractedField(document_id=doc.document_id, field_category="report_info", field_name="report_no", field_label="Report No", extracted_value="RPT-2026-991", confidence=0.95),
                    ExtractedField(document_id=doc.document_id, field_category="lab_test", field_name="hemoglobin", field_label="Hemoglobin", extracted_value="14.0", unit="g/dL", reference_range="12.0 - 17.5", confidence=0.95),
                    ExtractedField(document_id=doc.document_id, field_category="lab_test", field_name="hematocrit", field_label="Hematocrit", extracted_value="42.0", unit="%", reference_range="38 - 50", confidence=0.95),
                ])
                db.session.commit()

                report = run_comprehensive_report_verification(doc.document_id)
                self.assertEqual(report["total_checks"], 15)
                check_map = {c["id"]: c for c in report["checks"]}
                self.assertEqual(check_map["patient_consistency"]["status"], "passed")
                self.assertEqual(check_map["patient_id_validation"]["status"], "passed")
                self.assertEqual(check_map["report_date_verification"]["status"], "passed")
                self.assertEqual(check_map["missing_fields"]["status"], "passed")
                self.assertEqual(check_map["incorrect_fields"]["status"], "passed")
                self.assertEqual(check_map["test_result_consistency"]["status"], "passed")
                self.assertEqual(check_map["report_number_verification"]["status"], "passed")
                self.assertEqual(check_map["document_integrity"]["status"], "passed")

                # Check web route & JSON API for authorized patient
                with self.client.session_transaction() as sess:
                    sess["user_id"] = self.patient_id
                    sess["role"] = "patient"

                res_view = self.client.get(f"/verification/report/{doc.document_id}")
                self.assertEqual(res_view.status_code, 200)
                self.assertIn(b"15-Point Automated Verification Suite", res_view.data)

                res_api = self.client.get(f"/verification/api/report/{doc.document_id}")
                self.assertEqual(res_api.status_code, 200)
                self.assertEqual(res_api.get_json()["report"]["total_checks"], 15)

                # Reviewer case detail route includes 15-point checklist
                with self.client.session_transaction() as sess:
                    sess["user_id"] = self.reviewer_id
                    sess["role"] = "reviewer"
                res_case = self.client.get(f"/cases/{doc.document_id}")
                self.assertEqual(res_case.status_code, 200)
                self.assertIn(b"15-Point Automated Verification Suite", res_case.data)
            finally:
                if os.path.exists(temp_path):
                    os.remove(temp_path)

    def test_11_module15_auto_pdf_email_and_history_exports(self):
        """Verify automatic verification PDF dossier, QR issuance, email verification notice & CSV/Excel/PDF history exports."""
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp_dir, self.app.app_context():
            self.app.config["UPLOAD_FOLDER"] = tmp_dir
            self.app.config["MAIL_SEND_IN_TESTS"] = True

            with patch("services.auth_service.send_smtp_email", return_value=(True, "Delivered")) as mock_mail:
                res = submit_verification_decision(
                    document_id=self.doc_id,
                    reviewer_id=self.reviewer_id,
                    decision="verified",
                    notes="Verified and ready for automated PDF + email notice.",
                )

            self.assertTrue(res["success"])
            self.assertTrue(res["email_dispatched"])
            self.assertTrue(mock_mail.called)
            self.assertIsNotNone(res["auto_pdf_path"])
            self.assertTrue(os.path.exists(res["auto_pdf_path"]))
            with open(res["auto_pdf_path"], "rb") as f:
                self.assertTrue(f.read().startswith(b"%PDF"))

            email_audit = AuditTrailLog.query.filter_by(action_type="EMAIL_VERIFICATION_NOTIFICATION").first()
            self.assertIsNotNone(email_audit)

            # Reset flag so subsequent tests keep fast TESTING skip
            self.app.config["MAIL_SEND_IN_TESTS"] = False

            with self.client.session_transaction() as sess:
                sess["user_id"] = self.reviewer_id
                sess["role"] = "reviewer"

            # Direct verification PDF download route
            resp_auto_pdf = self.client.get(f"/cases/{self.doc_id}/verification-pdf")
            self.assertEqual(resp_auto_pdf.status_code, 200)
            self.assertTrue(resp_auto_pdf.data.startswith(b"%PDF"))
            resp_auto_pdf.close()

            # Verification history CSV, Excel, PDF exports
            resp_csv = self.client.get("/cases/history/export/csv")
            self.assertEqual(resp_csv.status_code, 200)
            self.assertEqual(resp_csv.mimetype, "text/csv")
            self.assertIn(b"Verified and ready for automated PDF", resp_csv.data)

            resp_xlsx = self.client.get("/cases/history/export/excel")
            self.assertEqual(resp_xlsx.status_code, 200)
            self.assertEqual(
                resp_xlsx.mimetype,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            self.assertTrue(resp_xlsx.data.startswith(b"PK"))

            resp_pdf = self.client.get("/cases/history/export/pdf")
            self.assertEqual(resp_pdf.status_code, 200)
            self.assertEqual(resp_pdf.mimetype, "application/pdf")
            self.assertTrue(resp_pdf.data.startswith(b"%PDF"))

            # History page displays export links
            resp_hist_html = self.client.get("/cases/history")
            self.assertEqual(resp_hist_html.status_code, 200)
            html = resp_hist_html.get_data(as_text=True)
            self.assertIn("/cases/history/export/csv", html)
            self.assertIn("/cases/history/export/excel", html)
            self.assertIn("/cases/history/export/pdf", html)


if __name__ == "__main__":
    unittest.main()
