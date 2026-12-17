import unittest
import uuid
from datetime import datetime, timezone, timedelta
from app import app
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument
from models.insurance import InsuranceClaim
from models.national_registry import HospitalRegistryEntry, RegistryVerificationAudit
from models.platform_analytics import ReviewerSLALog
from services.platform_analytics_service import platform_analytics_service


class TestPlatformAnalytics(unittest.TestCase):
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
        self.admin_user = User.query.filter_by(username="admin_test_plat").first()
        if not self.admin_user:
            self.admin_user = User(
                username="admin_test_plat",
                email="admin_plat@example.com",
                full_name="Admin Plat Tester",
                role="admin",
                is_active=True,
            )
            self.admin_user.set_password("Admin@12345")
            db.session.add(self.admin_user)

        # Seed patient user
        self.patient_user = User.query.filter_by(username="patient_test_plat").first()
        if not self.patient_user:
            self.patient_user = User(
                username="patient_test_plat",
                email="patient_plat@example.com",
                full_name="Patient Plat Tester",
                role="patient",
                is_active=True,
            )
            self.patient_user.set_password("Patient@12345")
            db.session.add(self.patient_user)

        db.session.commit()

        # Seed patient record
        self.patient = Patient.query.filter_by(user_id=self.patient_user.user_id).first()
        if not self.patient:
            self.patient = Patient(
                user_id=self.patient_user.user_id,
                global_pid="PID-TEST-PLAT-01",
                full_name="Patient Plat Tester",
                gender="Male",
                phone="9876543212",
            )
            db.session.add(self.patient)
            db.session.commit()

    def tearDown(self):
        db.session.rollback()
        self.app_context.pop()

    def test_01_executive_summary_calculation(self):
        """Test calculation of platform executive fraud metrics and exposure."""
        summary = platform_analytics_service.get_executive_fraud_summary()
        self.assertIsInstance(summary, dict)
        self.assertIn("total_documents", summary)
        self.assertIn("fraud_rate_pct", summary)
        self.assertIn("prevented_fraud_amount", summary)
        self.assertGreaterEqual(summary["total_documents"], 0)

    def test_02_facility_risk_heatmap_aggregation(self):
        """Test facility risk grouping, outlier identification, and blacklist flagging."""
        # Ensure at least one audit entry exists
        doc = MedicalDocument(
            patient_id=self.patient.patient_id,
            uploader_id=self.admin_user.user_id,
            document_type="lab_report",
            original_filename="heatmap_doc.pdf",
            stored_filename=f"heatmap_doc_{uuid.uuid4().hex[:8]}.pdf",
            file_path="uploads/heatmap_doc.pdf",
            file_size_bytes=1024,
            mime_type="application/pdf",
            sha256_hash="a" * 64,
            unified_risk_score=65.0,
            unified_risk_level="high",
        )
        db.session.add(doc)
        db.session.commit()

        audit = RegistryVerificationAudit(
            document_id=doc.document_id,
            hospital_name_extracted="City Care Hospital",
            hospital_status="BLACKLISTED",
            fraud_risk_score=80.0,
            verified_at=datetime.now(timezone.utc),
        )
        db.session.add(audit)
        db.session.commit()

        heatmap = platform_analytics_service.get_facility_risk_heatmap()
        self.assertIsInstance(heatmap, list)
        self.assertGreaterEqual(len(heatmap), 1)

        city_care = next((f for f in heatmap if "City Care" in f["facility_name"]), None)
        self.assertIsNotNone(city_care)
        self.assertTrue(city_care["blacklisted"])
        self.assertTrue(city_care["is_outlier"])
        self.assertGreaterEqual(city_care["mean_risk_score"], 50.0)

    def test_03_sla_resolution_logging(self):
        """Test recording of reviewer adjudication SLA events."""
        now = datetime.now(timezone.utc)
        start = now - timedelta(hours=3.5)

        log = platform_analytics_service.log_sla_resolution(
            document_id=1,
            reviewer_id=self.admin_user.user_id,
            assigned_at=start,
            resolved_at=now,
            action="VERIFIED",
            sla_threshold_hours=24.0,
        )
        self.assertEqual(log.sla_status, "MET")
        self.assertAlmostEqual(log.turnaround_hours, 3.5, delta=0.2)
        self.assertEqual(log.resolution_action, "VERIFIED")

        # Test breached SLA
        start_breached = now - timedelta(hours=30.0)
        log_breached = platform_analytics_service.log_sla_resolution(
            document_id=1,
            reviewer_id=self.admin_user.user_id,
            assigned_at=start_breached,
            resolved_at=now,
            action="REJECTED",
            sla_threshold_hours=24.0,
        )
        self.assertEqual(log_breached.sla_status, "BREACHED")
        self.assertGreater(log_breached.turnaround_hours, 24.0)

    def test_04_sla_turnaround_metrics(self):
        """Test calculation of average TAT and SLA compliance percentages."""
        stats = platform_analytics_service.get_sla_turnaround_metrics()
        self.assertIsInstance(stats, dict)
        self.assertIn("sla_compliance_pct", stats)
        self.assertIn("average_tat_hours", stats)
        self.assertIn("target_sla_hours", stats)
        self.assertEqual(stats["target_sla_hours"], 24.0)
        self.assertGreaterEqual(stats["sla_compliance_pct"], 0.0)

    def test_05_reviewer_performance_metrics(self):
        """Test adjudicator throughput and case resolution distribution."""
        reviewers = platform_analytics_service.get_reviewer_performance_metrics()
        self.assertIsInstance(reviewers, list)
        self.assertGreaterEqual(len(reviewers), 1)

        admin_metric = next((r for r in reviewers if r["reviewer_id"] == self.admin_user.user_id), None)
        self.assertIsNotNone(admin_metric)
        self.assertIn("verified_count", admin_metric)
        self.assertIn("rejected_count", admin_metric)

    def test_06_ai_human_alignment_confusion_matrix(self):
        """Test confusion matrix agreement between AI risk screening and human verification."""
        alignment = platform_analytics_service.get_ai_human_alignment_metrics()
        self.assertIsInstance(alignment, dict)
        self.assertIn("true_positive", alignment)
        self.assertIn("false_positive", alignment)
        self.assertIn("true_negative", alignment)
        self.assertIn("false_negative", alignment)
        self.assertIn("agreement_rate_pct", alignment)
        self.assertIn("ai_precision_pct", alignment)

    def test_07_dashboard_routes_and_rbac(self):
        """Test access control: admin permitted, patient forbidden, and JSON APIs."""
        # 1. Patient user session -> 403 or redirect
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_user.user_id
            sess["role"] = "patient"

        resp_patient = self.client.get("/platform-analytics/dashboard", follow_redirects=False)
        self.assertIn(resp_patient.status_code, [302, 403])

        resp_api_patient = self.client.get("/platform-analytics/api/summary")
        self.assertEqual(resp_api_patient.status_code, 403)

        # 2. Admin user session -> 200 OK
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_user.user_id
            sess["role"] = "admin"

        resp_admin = self.client.get("/platform-analytics/dashboard")
        self.assertEqual(resp_admin.status_code, 200)
        self.assertIn(b"Enterprise Platform Analytics", resp_admin.data)

        # 3. JSON API summary
        resp_api = self.client.get("/platform-analytics/api/summary")
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data["success"])
        self.assertIn("total_documents", data["summary"])

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()


if __name__ == "__main__":
    unittest.main()
