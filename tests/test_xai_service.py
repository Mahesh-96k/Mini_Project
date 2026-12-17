import unittest
import uuid
from datetime import datetime, timezone
from app import app
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, DuplicateRecord, TamperRecord, BillingAuditRecord
from models.ela_forensics import ELAForensicRecord
from models.xai_explanation import XAIExplanationRecord
from services.xai_service import xai_service


class TestXAIService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config["TESTING"] = True
        app.config["WTF_CSRF_ENABLED"] = False
        cls.client = app.test_client()

    def setUp(self):
        self.app_context = app.app_context()
        self.app_context.push()
        db.create_all()

        # Seed admin user
        self.admin_user = User.query.filter_by(username="admin_test_xai").first()
        if not self.admin_user:
            self.admin_user = User(
                username="admin_test_xai",
                email="admin_xai@example.com",
                full_name="Admin XAI Tester",
                role="admin",
                is_active=True,
            )
            self.admin_user.set_password("Admin@12345")
            db.session.add(self.admin_user)

        # Seed patient user
        self.patient_user = User.query.filter_by(username="patient_test_xai").first()
        if not self.patient_user:
            self.patient_user = User(
                username="patient_test_xai",
                email="patient_xai@example.com",
                full_name="Patient XAI Tester",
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
                global_pid="PID-TEST-XAI-01",
                full_name="Patient XAI Tester",
                gender="Male",
                phone="9876543214",
            )
            db.session.add(self.patient)
            db.session.commit()

        # Clean document fixture
        self.clean_doc = MedicalDocument(
            patient_id=self.patient.patient_id,
            uploader_id=self.admin_user.user_id,
            document_type="lab_report",
            original_filename="clean_lab_report.pdf",
            stored_filename=f"clean_lab_{uuid.uuid4().hex[:8]}.pdf",
            file_path="uploads/clean_lab_report.pdf",
            file_size_bytes=1024,
            mime_type="application/pdf",
            sha256_hash="c" * 64,
            extracted_text_raw="Clean Blood Test: Hemoglobin 14.5 g/dL",
        )

        # Tampered document fixture
        self.tampered_doc = MedicalDocument(
            patient_id=self.patient.patient_id,
            uploader_id=self.admin_user.user_id,
            document_type="bill",
            original_filename="tampered_bill.pdf",
            stored_filename=f"tampered_bill_{uuid.uuid4().hex[:8]}.pdf",
            file_path="uploads/tampered_bill.pdf",
            file_size_bytes=1024,
            mime_type="application/pdf",
            sha256_hash="d" * 64,
            extracted_text_raw="Hospital Bill with math error",
        )
        db.session.add_all([self.clean_doc, self.tampered_doc])
        db.session.commit()

    def tearDown(self):
        db.session.rollback()
        self.app_context.pop()

    def test_01_explain_document_clean(self):
        """Test XAI attribution on a clean document produces low risk and stabilizing factors."""
        res = xai_service.explain_document_risk(self.clean_doc.document_id)
        self.assertTrue(res["success"])
        self.assertEqual(res["risk_band"], "LOW")
        self.assertLessEqual(res["final_predicted_risk"], 25.0)

        # Check attributions
        attrs = res["feature_attributions"]
        self.assertGreaterEqual(len(attrs), 5)
        # Clean doc should have negative/stabilizing weights
        neg_count = sum(1 for a in attrs if a["direction"] == "RISK_DECREASING")
        self.assertGreater(neg_count, 0)

    def test_02_explain_document_tampered(self):
        """Test XAI attribution on tampered document isolates adverse risk drivers."""
        # Add ELA anomaly and billing discrepancy
        ela = ELAForensicRecord(
            document_id=self.tampered_doc.document_id,
            anomaly_score=55.0,
            is_tampered=True,
            mean_error_level=12.0,
            max_error_level=80.0,
        )
        bill = BillingAuditRecord(
            bill_doc_id=self.tampered_doc.document_id,
            total_billed_amount=5000.0,
            calculated_sum_amount=3200.0,
            math_discrepancy_amount=1800.0,
            math_valid=False,
            discrepancy_score=36.0,
            audit_status="flagged",
        )
        db.session.add_all([ela, bill])
        db.session.commit()

        res = xai_service.explain_document_risk(self.tampered_doc.document_id)
        self.assertTrue(res["success"])
        self.assertIn(res["risk_band"], ["HIGH", "CRITICAL"])
        self.assertGreaterEqual(res["final_predicted_risk"], 50.0)

        # Verify ELA and billing drivers are flagged positive
        ela_attr = next((a for a in res["feature_attributions"] if a["feature"] == "ela_compression_divergence"), None)
        self.assertIsNotNone(ela_attr)
        self.assertEqual(ela_attr["direction"], "RISK_INCREASING")
        self.assertGreater(ela_attr["weight"], 0.0)

        bill_attr = next((a for a in res["feature_attributions"] if a["feature"] == "billing_calculation_discrepancy"), None)
        self.assertIsNotNone(bill_attr)
        self.assertEqual(bill_attr["direction"], "RISK_INCREASING")

    def test_03_decision_tree_path_generation(self):
        """Test generation of hierarchical if-then decision path steps."""
        res = xai_service.explain_document_risk(self.clean_doc.document_id)
        path = res["decision_tree_path"]
        self.assertIsInstance(path, list)
        self.assertGreaterEqual(len(path), 6)
        self.assertTrue(path[0].startswith("Root:"))
        self.assertTrue(any("Conclusion:" in step for step in path))

    def test_04_clinical_narrative_synthesis(self):
        """Test that plain-language clinical narrative explains risk factors without raw jargon."""
        res = xai_service.explain_document_risk(self.clean_doc.document_id)
        narrative = res["clinical_narrative"]
        self.assertIsInstance(narrative, str)
        self.assertIn("LOW", narrative)
        self.assertIn("verification", narrative.lower())

    def test_05_waterfall_weights_sum_integrity(self):
        """Test mathematical consistency between baseline prior, weights delta, and final score."""
        res = xai_service.explain_document_risk(self.clean_doc.document_id)
        base = res["base_value"]
        total_delta = sum(a["weight"] for a in res["feature_attributions"])
        expected = max(0.0, min(100.0, base + total_delta))
        self.assertAlmostEqual(res["final_predicted_risk"], expected, places=1)

    def test_06_database_persistence_and_audit_trail(self):
        """Test that explanation record and audit trail are saved to the database."""
        res = xai_service.explain_document_risk(self.clean_doc.document_id)

        record = XAIExplanationRecord.query.filter_by(document_id=self.clean_doc.document_id).first()
        self.assertIsNotNone(record)
        self.assertAlmostEqual(record.final_predicted_risk, res["final_predicted_risk"], places=1)
        self.assertGreaterEqual(len(record.get_attributions()), 5)
        self.assertGreaterEqual(len(record.get_decision_path()), 5)

    def test_07_web_routes_and_rbac(self):
        """Test inspection web view, API attribution endpoint, and session RBAC."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_user.user_id
            sess["role"] = "admin"

        # Web inspect route
        resp = self.client.get(f"/xai/inspect/{self.clean_doc.document_id}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Explainable AI (XAI) Feature Attribution", resp.data)

        # API endpoint
        resp_api = self.client.get(f"/xai/api/attribution/{self.clean_doc.document_id}")
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data["success"])
        self.assertIn("feature_attributions", data)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()


if __name__ == "__main__":
    unittest.main()
