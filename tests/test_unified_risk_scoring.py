import os
import sys
import unittest
from datetime import datetime, date

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask, session
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import (
    MedicalDocument,
    ExtractedField,
    DuplicateRecord,
    TamperRecord,
    PrescriptionConsistencyRecord,
    BillingAuditRecord,
    DocumentRiskEvaluation,
)

from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from routes.verification_routes import verify_bp
from routes.patient_routes import patient_bp
from routes.comparison_routes import compare_bp
from routes.consistency_routes import consistency_bp
from routes.billing_routes import billing_bp
from routes.risk_routes import risk_bp

from services.risk_scoring_engine import evaluate_document_risk


class UnifiedRiskScoringTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "risk-engine-test-secret-key-10"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(dup_bp)
        self.app.register_blueprint(tamper_bp)
        self.app.register_blueprint(verify_bp)
        self.app.register_blueprint(patient_bp)
        self.app.register_blueprint(compare_bp)
        self.app.register_blueprint(consistency_bp)
        self.app.register_blueprint(billing_bp)
        self.app.register_blueprint(risk_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Users
            self.u_patient = User(
                username="kavita_patient",
                email="kavita@test.org",
                full_name="Kavita Rao",
                role="patient",
                is_active=True,
            )
            self.u_patient.set_password("SecurePass123!")

            self.u_reviewer = User(
                username="dr_investigator",
                email="investigator@test.org",
                full_name="Dr. Senior Investigator",
                role="reviewer",
                is_active=True,
            )
            self.u_reviewer.set_password("SecurePass123!")

            self.u_other_patient = User(
                username="other_pat_user",
                email="other_pat@test.org",
                full_name="Other User",
                role="patient",
                is_active=True,
            )
            self.u_other_patient.set_password("SecurePass123!")

            db.session.add_all([self.u_patient, self.u_reviewer, self.u_other_patient])
            db.session.commit()

            self.pat_id = self.u_patient.user_id
            self.rev_id = self.u_reviewer.user_id
            self.other_pat_id = self.u_other_patient.user_id

            # Seed Patient
            self.patient = Patient(
                user_id=self.pat_id,
                global_pid="PID-RISK-001",
                full_name="Kavita Rao",
                date_of_birth=date(1988, 3, 15),
                gender="Female",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_record_id = self.patient.patient_id

            # Seed Clean Document
            self.clean_doc = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="lab_report",
                original_filename="clean_blood_work.pdf",
                stored_filename="clean_doc.pdf",
                file_path="test_uploads_tmp/clean_doc.pdf",
                file_size_bytes=45000,
                mime_type="application/pdf",
                sha256_hash="hash_clean_12345",
                verification_status="verified",
                upload_timestamp=datetime(2026, 1, 10, 10, 0),
            )
            db.session.add(self.clean_doc)
            db.session.commit()
            self.clean_doc_id = self.clean_doc.document_id

            # Add regular fields
            f_date = ExtractedField(
                document_id=self.clean_doc_id,
                field_category="date",
                field_name="report_date",
                field_label="Report Date",
                extracted_value="2026-01-10",
            )
            f_test = ExtractedField(
                document_id=self.clean_doc_id,
                field_category="lab_test",
                field_name="glucose",
                field_label="Fasting Blood Sugar",
                extracted_value="88 mg/dL",
                unit="mg/dL",
                reference_range="70 - 100",
            )
            db.session.add_all([f_date, f_test])
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -----------------------------------------------------------------
    # Test 1: Clean Document Low Risk Evaluation
    # -----------------------------------------------------------------
    def test_01_clean_document_low_risk(self):
        with self.app.app_context():
            res = evaluate_document_risk(self.clean_doc_id)
            self.assertIsNotNone(res["evaluation_id"])
            self.assertLess(res["unified_risk_score"], 30.0)
            self.assertEqual(res["unified_risk_level"], "low")
            self.assertEqual(len(res["indicators"]), 0)
            self.assertEqual(res["subscores"]["tampering"], 0.0)
            self.assertEqual(res["subscores"]["duplicate"], 0.0)

    # -----------------------------------------------------------------
    # Test 2: Tamper-Driven Critical Risk Detection
    # -----------------------------------------------------------------
    def test_02_tamper_driven_critical_risk(self):
        with self.app.app_context():
            # Add severe tampering records
            t1 = TamperRecord(
                document_id=self.clean_doc_id,
                detection_type="font_inconsistency",
                severity="critical",
                confidence_score=0.95,
                evidence_description="Discontinuous font embedding in diagnostic value block.",
            )
            t2 = TamperRecord(
                document_id=self.clean_doc_id,
                detection_type="image_ela",
                severity="high",
                confidence_score=0.88,
                evidence_description="High compression error level analysis variance around patient name.",
            )
            db.session.add_all([t1, t2])
            db.session.commit()

            res = evaluate_document_risk(self.clean_doc_id)
            self.assertGreaterEqual(res["subscores"]["tampering"], 50.0)
            self.assertGreaterEqual(res["unified_risk_score"], 30.0)
            dim_codes = [ind["dimension"] for ind in res["indicators"]]
            self.assertIn("tampering", dim_codes)

    # -----------------------------------------------------------------
    # Test 3: Duplicate Match Penalty Detection
    # -----------------------------------------------------------------
    def test_03_duplicate_match_penalty(self):
        with self.app.app_context():
            # Seed another document and a cross-patient exact duplicate match
            dup_match = DuplicateRecord(
                document_id=self.clean_doc_id,
                matched_document_id=999,
                match_type="exact_sha256",
                similarity_percentage=100.0,
                is_cross_patient_duplicate=True,
            )
            db.session.add(dup_match)
            db.session.commit()

            res = evaluate_document_risk(self.clean_doc_id)
            self.assertGreaterEqual(res["subscores"]["duplicate"], 80.0)
            codes = [ind["code"] for ind in res["indicators"]]
            self.assertIn("EXACT_HASH_COLLISION", codes)

    # -----------------------------------------------------------------
    # Test 4: Billing Discrepancy Compounding
    # -----------------------------------------------------------------
    def test_04_billing_discrepancy_compounding(self):
        with self.app.app_context():
            # Add an audited bill discrepancy record linked to this document
            bill_audit = BillingAuditRecord(
                bill_doc_id=self.clean_doc_id,
                total_billed_amount=2500.0,
                calculated_sum_amount=1200.0,
                math_discrepancy_amount=1300.0,
                math_valid=False,
                unperformed_lab_items_count=2,
                discrepancy_score=40.0,
                audit_status="flagged",
            )
            db.session.add(bill_audit)
            db.session.commit()

            res = evaluate_document_risk(self.clean_doc_id)
            self.assertGreater(res["subscores"]["billing"], 0.0)
            dim_codes = [ind["dimension"] for ind in res["indicators"]]
            self.assertIn("billing", dim_codes)

    # -----------------------------------------------------------------
    # Test 5: Clinical Data Separation & Medical Disclaimer
    # -----------------------------------------------------------------
    def test_05_clinical_data_separation_and_disclaimer(self):
        with self.app.app_context():
            # Add abnormal test value (e.g. severe hyperglycemia)
            f_abnormal = ExtractedField(
                document_id=self.clean_doc_id,
                field_category="lab_test",
                field_name="glucose_severe",
                field_label="Blood Glucose (Random)",
                extracted_value="310 mg/dL",
                unit="mg/dL",
                reference_range="70 - 140",
            )
            db.session.add(f_abnormal)
            db.session.commit()

            res = evaluate_document_risk(self.clean_doc_id)
            self.assertEqual(len(res["clinical_findings"]), 1)
            self.assertEqual(res["clinical_findings"][0]["test_name"], "Blood Glucose (Random)")
            # Clinical disclaimer must be explicitly present
            self.assertIn("NOT proof of fraud", res["clinical_disclaimer"])
            # Fraud indicators list must still be empty because clinical variation is NOT fraud!
            self.assertEqual(len(res["indicators"]), 0)

    # -----------------------------------------------------------------
    # Test 6: Recommendations Generation Check
    # -----------------------------------------------------------------
    def test_06_recommendations_generation(self):
        with self.app.app_context():
            # When low risk, recommendations advise expedited processing
            res_clean = evaluate_document_risk(self.clean_doc_id)
            self.assertTrue(any("expedited" in r.lower() for r in res_clean["recommendations"]))

            # When high risk, recommendations advise administrative hold
            t_crit = TamperRecord(
                document_id=self.clean_doc_id,
                detection_type="rule_engine",
                severity="critical",
                confidence_score=1.0,
                evidence_description="Multiple manipulated values.",
            )
            dup_crit = DuplicateRecord(
                document_id=self.clean_doc_id,
                matched_document_id=888,
                match_type="exact_sha256",
                similarity_percentage=100.0,
                is_cross_patient_duplicate=True,
            )
            db.session.add_all([t_crit, dup_crit])
            db.session.commit()

            res_high = evaluate_document_risk(self.clean_doc_id)
            self.assertIn(res_high["unified_risk_level"], ("high", "critical"))
            self.assertTrue(any("hold" in r.lower() for r in res_high["recommendations"]))

    # -----------------------------------------------------------------
    # Test 7: RBAC Access Control & Scorecard JSON API Verification
    # -----------------------------------------------------------------
    def test_07_rbac_and_scorecard_api(self):
        # 1. Patient viewing own document scorecard
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_id
            sess["role"] = "patient"

        resp = self.client.get(f"/risk/{self.clean_doc_id}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Explainable Risk Scorecard", resp.data)

        # 2. Other patient viewing someone else's document -> 403 Forbidden
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.other_pat_id
            sess["role"] = "patient"

        resp_forbidden = self.client.get(f"/risk/{self.clean_doc_id}")
        self.assertEqual(resp_forbidden.status_code, 403)

        # 3. Reviewer role has full access
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["role"] = "reviewer"

        resp_rev = self.client.get(f"/risk/{self.clean_doc_id}")
        self.assertEqual(resp_rev.status_code, 200)

        # 4. JSON REST API endpoint
        resp_api = self.client.get(f"/risk/api/{self.clean_doc_id}")
        self.assertEqual(resp_api.status_code, 200)
        api_data = resp_api.get_json()
        self.assertTrue(api_data["success"])
        self.assertEqual(api_data["data"]["document_id"], self.clean_doc_id)
        self.assertIn("subscores", api_data["data"])

    # -----------------------------------------------------------------
    # Test 8: Module 13 Field Highlighting, History, Comparison & Verification Status
    # -----------------------------------------------------------------
    def test_08_module13_field_highlighting_history_comparison_and_review(self):
        from models.document import VerificationCase
        from services.risk_scoring_engine import compare_document_risk

        with self.app.app_context():
            # Seed extracted fields & tamper indicator matching field name for suspicious field highlighting
            f_billed = ExtractedField(
                document_id=self.clean_doc_id,
                field_category="billing",
                field_name="billed_total",
                field_label="Billed Total",
                extracted_value="95000",
                confidence=0.45,
            )
            f_patient = ExtractedField(
                document_id=self.clean_doc_id,
                field_category="patient",
                field_name="patient_name",
                field_label="Patient Name",
                extracted_value="",
                confidence=0.80,
            )
            t_field = TamperRecord(
                document_id=self.clean_doc_id,
                detection_type="font_inconsistency",
                severity="high",
                confidence_score=0.90,
                evidence_description="Font anomaly detected on Billed Total value 95000.",
            )
            db.session.add_all([f_billed, f_patient, t_field])

            # Seed second document for same patient for Risk Score Comparison
            doc_main = MedicalDocument.query.get(self.clean_doc_id)
            doc2 = MedicalDocument(
                patient_id=doc_main.patient_id,
                uploader_id=self.rev_id,
                document_type="lab_report",
                original_filename="baseline_clean.pdf",
                stored_filename="baseline_clean_stored.pdf",
                file_path="/tmp/baseline_clean_stored.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="c" * 64,
                verification_status="verified",
                unified_risk_score=10.0,
                unified_risk_level="low",
            )
            db.session.add(doc2)
            db.session.flush()
            doc2_id = doc2.document_id

            # Run 2 evaluations on clean_doc_id so risk_history tracks progression
            evaluate_document_risk(self.clean_doc_id)
            doc_main = MedicalDocument.query.get(self.clean_doc_id)
            doc_main.verification_status = "rejected"
            doc_main.verified_by = self.rev_id
            doc_main.verified_at = datetime.utcnow()
            doc_main.reviewer_notes = "Verified font discrepancy on billing line item."
            doc_main.rejection_reason = "Manipulated total figure"
            db.session.add(VerificationCase(
                document_id=self.clean_doc_id,
                reviewer_id=self.rev_id,
                previous_status="pending",
                decision="rejected",
                notes="Verified font discrepancy on billing line item.",
                rejection_reason="Manipulated total figure",
            ))
            db.session.commit()

            res2 = evaluate_document_risk(self.clean_doc_id)
            self.assertGreaterEqual(len(res2["suspicious_fields"]), 2)
            sf_names = [sf["field_name"] for sf in res2["suspicious_fields"]]
            self.assertIn("billed_total", sf_names)
            self.assertIn("patient_name", sf_names)

            self.assertGreaterEqual(len(res2["risk_history"]), 2)
            self.assertEqual(res2["human_verification"]["status"], "rejected")
            self.assertIn("Verified font discrepancy", res2["human_verification"]["reviewer_notes"])

            cmp_res = compare_document_risk(self.clean_doc_id, other_doc_id=doc2_id)
            self.assertTrue(cmp_res["has_comparison"])
            self.assertGreater(cmp_res["score_delta"], 0.0)

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["role"] = "reviewer"

        resp_hist = self.client.get(f"/risk/api/{self.clean_doc_id}/history")
        self.assertEqual(resp_hist.status_code, 200)
        hist_json = resp_hist.get_json()
        self.assertGreaterEqual(len(hist_json["risk_history"]), 2)
        self.assertEqual(hist_json["human_verification"]["status"], "rejected")

        resp_cmp = self.client.get(f"/risk/api/compare?doc_id={self.clean_doc_id}&other_doc_id={doc2_id}")
        self.assertEqual(resp_cmp.status_code, 200)
        self.assertTrue(resp_cmp.get_json()["comparison"]["has_comparison"])

        resp_html = self.client.get(f"/risk/{self.clean_doc_id}")
        self.assertEqual(resp_html.status_code, 200)
        html_body = resp_html.get_data(as_text=True)
        self.assertIn("Human Verification Status &amp; Reviewer Comments", html_body)
        self.assertIn("Suspicious Field Highlighting", html_body)
        self.assertIn("Risk History Tracking", html_body)
        self.assertIn("Risk Score Comparison", html_body)


if __name__ == "__main__":
    unittest.main()
