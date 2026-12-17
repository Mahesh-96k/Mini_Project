import os
import sys
import unittest
from datetime import datetime, date, timedelta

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
from routes.analytics_routes import analytics_bp

from services.analytics_service import (
    get_platform_analytics,
    export_analytics_csv,
    export_analytics_pdf,
    export_analytics_excel,
)


class AnalyticsDashboardTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "analytics-test-secret-key-11"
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
        self.app.register_blueprint(analytics_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Users
            self.u_reviewer = User(
                username="lead_analyst",
                email="analyst@meditrust.org",
                full_name="Dr. Analyst Lead",
                role="reviewer",
                is_active=True,
            )
            self.u_reviewer.set_password("SecurePass123!")

            self.u_admin = User(
                username="admin_exec",
                email="admin@meditrust.org",
                full_name="Executive Administrator",
                role="admin",
                is_active=True,
            )
            self.u_admin.set_password("AdminPass123#")

            self.u_patient = User(
                username="test_patient_user",
                email="patient@meditrust.org",
                full_name="Ramesh Gupta",
                role="patient",
                is_active=True,
            )
            self.u_patient.set_password("PatientPass123!")

            db.session.add_all([self.u_reviewer, self.u_admin, self.u_patient])
            db.session.commit()

            self.rev_id = self.u_reviewer.user_id
            self.admin_id = self.u_admin.user_id
            self.pat_id = self.u_patient.user_id

            # Seed Patient
            self.patient = Patient(
                user_id=self.pat_id,
                global_pid="PID-ANALYTICS-01",
                full_name="Ramesh Gupta",
                date_of_birth=date(1985, 4, 12),
                gender="Male",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_record_id = self.patient.patient_id

            now = datetime.utcnow()

            # Seed 3 Documents: 1 Clean Verified, 1 Medium Pending, 1 Critical Flagged
            self.doc1 = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="lab_report",
                original_filename="clean_blood_work.pdf",
                stored_filename="doc1.pdf",
                file_path="test_uploads_tmp/doc1.pdf",
                file_size_bytes=42000,
                mime_type="application/pdf",
                sha256_hash="hash_clean_001",
                verification_status="verified",
                unified_risk_level="low",
                unified_risk_score=10.0,
                upload_timestamp=now - timedelta(days=2),
            )

            self.doc2 = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="prescription",
                original_filename="rx_order.pdf",
                stored_filename="doc2.pdf",
                file_path="test_uploads_tmp/doc2.pdf",
                file_size_bytes=32000,
                mime_type="application/pdf",
                sha256_hash="hash_rx_002",
                verification_status="pending",
                unified_risk_level="medium",
                unified_risk_score=45.0,
                upload_timestamp=now - timedelta(days=1),
            )

            self.doc3 = MedicalDocument(
                patient_id=self.patient_record_id,
                uploader_id=self.pat_id,
                document_type="bill",
                original_filename="tampered_bill.pdf",
                stored_filename="doc3.pdf",
                file_path="test_uploads_tmp/doc3.pdf",
                file_size_bytes=52000,
                mime_type="application/pdf",
                sha256_hash="hash_tampered_003",
                verification_status="rejected",
                unified_risk_level="critical",
                unified_risk_score=92.0,
                upload_timestamp=now,
            )

            db.session.add_all([self.doc1, self.doc2, self.doc3])
            db.session.commit()

            # Seed forensic records
            t_rec = TamperRecord(
                document_id=self.doc3.document_id,
                detection_type="font_inconsistency",
                severity="critical",
                confidence_score=0.95,
                evidence_description="Manipulated billing totals.",
            )
            bill_audit = BillingAuditRecord(
                bill_doc_id=self.doc3.document_id,
                total_billed_amount=4500.0,
                calculated_sum_amount=2000.0,
                math_discrepancy_amount=2500.0,
                math_valid=False,
                unperformed_lab_items_count=2,
                discrepancy_score=30.0,
                audit_status="flagged",
            )
            db.session.add_all([t_rec, bill_audit])
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -----------------------------------------------------------------
    # Test 1: KPI Computation and Rate Percentages
    # -----------------------------------------------------------------
    def test_01_kpi_computation_and_rates(self):
        with self.app.app_context():
            res = get_platform_analytics()
            kpis = res["kpis"]
            self.assertEqual(kpis["total_documents"], 3)
            self.assertEqual(kpis["verified_count"], 1)
            self.assertEqual(kpis["pending_count"], 1)
            self.assertEqual(kpis["rejected_count"], 1)
            self.assertEqual(kpis["flagged_fraud_count"], 1)
            self.assertAlmostEqual(kpis["verified_clean_rate"], 33.3, places=1)
            self.assertAlmostEqual(kpis["fraud_rate_pct"], 33.3, places=1)
            self.assertEqual(kpis["total_billing_discrepancy_amount"], 2500.0)

    # -----------------------------------------------------------------
    # Test 2: Risk Distribution Breakdown
    # -----------------------------------------------------------------
    def test_02_risk_distribution_breakdown(self):
        with self.app.app_context():
            res = get_platform_analytics()
            dist = res["risk_distribution"]
            self.assertEqual(dist["low"], 1)
            self.assertEqual(dist["medium"], 1)
            self.assertEqual(dist["critical"], 1)
            self.assertEqual(dist["high"], 0)

    # -----------------------------------------------------------------
    # Test 3: Time Range Filtering
    # -----------------------------------------------------------------
    def test_03_time_filtering(self):
        with self.app.app_context():
            # Today should only pick doc3 uploaded today
            res_today = get_platform_analytics(time_range="today")
            self.assertEqual(res_today["kpis"]["total_documents"], 1)
            self.assertEqual(res_today["kpis"]["flagged_fraud_count"], 1)

            # All time should include all 3
            res_all = get_platform_analytics(time_range="all")
            self.assertEqual(res_all["kpis"]["total_documents"], 3)

    # -----------------------------------------------------------------
    # Test 4: Attack Vectors Breakdown
    # -----------------------------------------------------------------
    def test_04_attack_vectors_and_biomarkers(self):
        with self.app.app_context():
            res = get_platform_analytics()
            vecs = res["attack_vectors"]
            self.assertIn("Tampering & Font Alteration", vecs["labels"])
            self.assertIn("Billing Discrepancy", vecs["labels"])
            # Tampering and billing counts should be >= 1
            self.assertGreaterEqual(vecs["counts"][0], 1)
            self.assertGreaterEqual(vecs["counts"][4], 1)

    # -----------------------------------------------------------------
    # Test 5: CSV Export Format Verification
    # -----------------------------------------------------------------
    def test_05_csv_export_format(self):
        with self.app.app_context():
            data = get_platform_analytics()
            csv_str = export_analytics_csv(data)
            self.assertIn("MediTrust Forensic Healthcare Analytics Report", csv_str)
            self.assertIn("Total Processed Documents,3", csv_str)
            self.assertIn("Total Billing Discrepancy Amount (INR),INR 2500.00", csv_str)
            self.assertIn("Forensic Risk Classification Breakdown", csv_str)

    # -----------------------------------------------------------------
    # Test 6: RBAC Access Control
    # -----------------------------------------------------------------
    def test_06_rbac_access_control(self):
        # 1. Reviewer has access -> 200 OK
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["role"] = "reviewer"

        resp_rev = self.client.get("/analytics")
        self.assertEqual(resp_rev.status_code, 200)
        self.assertIn(b"Executive Healthcare Analytics Cockpit", resp_rev.data)

        # 2. Admin has access -> 200 OK
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["role"] = "admin"

        resp_admin = self.client.get("/analytics")
        self.assertEqual(resp_admin.status_code, 200)

        # 3. Patient user redirected to patient portal
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_id
            sess["role"] = "patient"

        resp_pat = self.client.get("/analytics")
        self.assertEqual(resp_pat.status_code, 302)

    # -----------------------------------------------------------------
    # Test 7: JSON API & CSV Download Endpoints
    # -----------------------------------------------------------------
    def test_07_json_api_and_csv_download(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["role"] = "reviewer"

        # 1. API endpoint
        resp_api = self.client.get("/analytics/api/metrics")
        self.assertEqual(resp_api.status_code, 200)
        json_data = resp_api.get_json()
        self.assertTrue(json_data["success"])
        self.assertEqual(json_data["data"]["kpis"]["total_documents"], 3)

        # 2. CSV download endpoint
        resp_csv = self.client.get("/analytics/export/csv")
        self.assertEqual(resp_csv.status_code, 200)
        self.assertEqual(resp_csv.mimetype, "text/csv")
        self.assertIn(b"MediTrust Forensic Healthcare Analytics Report", resp_csv.data)

    # -----------------------------------------------------------------
    # Test 8: All 18 Dashboard & Graphs Dimensions + Date Filters
    # -----------------------------------------------------------------
    def test_08_extended_dashboard_metrics_and_date_filters(self):
        with self.app.app_context():
            docs = MedicalDocument.query.order_by(MedicalDocument.document_id.asc()).all()
            d1, d2, d3 = docs[0], docs[1], docs[2]
            d1.processing_status = "extracted"
            d1.ocr_method = "PyMuPDF (Digital PDF)"
            d1.average_confidence = 0.94
            d1.tamper_scan_timestamp = d1.upload_timestamp + timedelta(seconds=3)

            d2.processing_status = "extracted"
            d2.ocr_method = "Tesseract OCR"
            d2.average_confidence = 0.72
            d2.tamper_scan_timestamp = d2.upload_timestamp + timedelta(seconds=12)

            d3.processing_status = "pending"

            db.session.add_all([
                ExtractedField(
                    document_id=d1.document_id,
                    field_category="hospital",
                    field_name="hospital_name",
                    field_label="Hospital",
                    extracted_value="Apollo Hospital",
                ),
                ExtractedField(
                    document_id=d1.document_id,
                    field_category="lab",
                    field_name="lab_name",
                    field_label="Laboratory",
                    extracted_value="CityCare Diagnostics",
                ),
                ExtractedField(
                    document_id=d1.document_id,
                    field_category="lab_test",
                    field_name="fasting_glucose",
                    field_label="Fasting Glucose",
                    extracted_value="185",
                    reference_range="70 - 100",
                ),
                DuplicateRecord(
                    document_id=d2.document_id,
                    matched_document_id=d1.document_id,
                    match_type="perceptual_image_hash",
                    similarity_percentage=98.0,
                    is_cross_patient_duplicate=True,
                    evidence_text="Matched visual layout.",
                ),
            ])
            db.session.commit()

            data = get_platform_analytics()
            self.assertEqual(data["kpis"]["total_uploaded"], 3)
            self.assertEqual(data["kpis"]["total_processed"], 2)
            self.assertEqual(len(data["trends"]["daily"]["labels"]), 14)
            self.assertEqual(len(data["trends"]["weekly"]["labels"]), 8)
            self.assertEqual(len(data["trends"]["monthly"]["labels"]), 6)
            self.assertEqual(data["duplicate_stats"]["total_matches"], 1)
            self.assertEqual(data["duplicate_stats"]["cross_patient_count"], 1)
            self.assertIn("Apollo Hospital", data["hospital_stats"]["labels"])
            self.assertIn("CityCare Diagnostics", data["laboratory_stats"]["labels"])
            self.assertIn("Fasting Glucose", data["biomarker_outliers"]["labels"])
            self.assertGreater(data["ocr_stats"]["average_confidence_pct"], 0)
            self.assertEqual(data["verification_stats"]["pending"], 1)
            self.assertEqual(data["verification_stats"]["completed"], 2)
            self.assertEqual(data["processing_time_stats"]["sample_count"], 2)
            self.assertEqual(sum(data["risk_score_distribution"]["counts"]), 3)
            self.assertGreaterEqual(sum(data["fraud_indicator_categories"]["counts"]), 2)
            self.assertEqual(data["fp_fn_analysis"]["true_positive"], 1)
            self.assertEqual(data["fp_fn_analysis"]["true_negative"], 1)

            # Custom date range filtering
            today_str = datetime.utcnow().strftime("%Y-%m-%d")
            filtered = get_platform_analytics(start_date=today_str, end_date=today_str)
            self.assertEqual(filtered["kpis"]["total_uploaded"], 1)

    # -----------------------------------------------------------------
    # Test 9: PDF and Excel Dashboard Export Endpoints
    # -----------------------------------------------------------------
    def test_09_pdf_and_excel_exports(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["role"] = "reviewer"

        resp_pdf = self.client.get("/analytics/export/pdf")
        self.assertEqual(resp_pdf.status_code, 200)
        self.assertEqual(resp_pdf.mimetype, "application/pdf")
        self.assertTrue(resp_pdf.data.startswith(b"%PDF"))

        resp_xlsx = self.client.get("/analytics/export/excel")
        self.assertEqual(resp_xlsx.status_code, 200)
        self.assertEqual(
            resp_xlsx.mimetype,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        # XLSX files are ZIP archives starting with PK
        self.assertTrue(resp_xlsx.data.startswith(b"PK"))

    # -----------------------------------------------------------------
    # Test 10: Module 11 Hospital & Laboratory Administrative Analytics
    # -----------------------------------------------------------------
    def test_10_module11_institution_administrative_analytics(self):
        from models.document import FieldCorrectionHistory, VerificationCase
        from services.analytics_service import get_institution_analytics

        with self.app.app_context():
            docs = MedicalDocument.query.order_by(MedicalDocument.document_id.asc()).all()
            d1, d2, d3 = docs[0], docs[1], docs[2]

            # Seed 3 documents at Apollo Hospital & CityCare Diagnostics (sufficient sample >= 3)
            for idx, doc in enumerate([d1, d2, d3]):
                doc.processing_status = "extracted" if idx < 2 else "failed"
                doc.ocr_method = "Tesseract OCR"
                doc.average_confidence = 0.52 if idx > 0 else 0.91  # 2 low-OCR quality issues
                doc.tamper_scan_timestamp = doc.upload_timestamp + timedelta(seconds=10 + idx * 5)
                doc.verification_status = "verified" if idx == 0 else ("rejected" if idx == 1 else "pending")
                if idx == 0:
                    doc.verified_at = doc.upload_timestamp + timedelta(hours=4)

            # Seed 1 document at Small Clinic (insufficient sample < 3)
            d4 = MedicalDocument(
                patient_id=d1.patient_id,
                uploader_id=self.rev_id,
                document_type="lab_report",
                original_filename="small_clinic.pdf",
                stored_filename="small_clinic_stored.pdf",
                file_path="/tmp/small_clinic_stored.pdf",
                file_size_bytes=2048,
                mime_type="application/pdf",
                sha256_hash="b" * 64,
                processing_status="extracted",
                average_confidence=0.88,
                verification_status="verified",
                verified_at=datetime.utcnow(),
                upload_timestamp=datetime.utcnow() - timedelta(hours=2),
            )
            db.session.add(d4)
            db.session.flush()

            # Fields for Apollo Hospital & CityCare Diagnostics across d1..d3
            for doc in (d1, d2, d3):
                db.session.add_all([
                    ExtractedField(
                        document_id=doc.document_id,
                        field_category="hospital",
                        field_name="hospital_name",
                        field_label="Hospital",
                        extracted_value="Apollo Hospital",
                    ),
                    ExtractedField(
                        document_id=doc.document_id,
                        field_category="lab",
                        field_name="lab_name",
                        field_label="Laboratory",
                        extracted_value="CityCare Diagnostics",
                    ),
                ])

            # Seed corrected field + history on d1, out-of-range lab test on d1, missing metadata on d2/d3
            f_corr = ExtractedField(
                document_id=d1.document_id,
                field_category="report_info",
                field_name="report_no",
                field_label="Report Number",
                extracted_value="RPT-00",
                corrected_value="RPT-101",
                is_corrected=True,
            )
            f_lab = ExtractedField(
                document_id=d1.document_id,
                field_category="lab_test",
                field_name="hemoglobin",
                field_label="Hemoglobin",
                extracted_value="8.5",
                unit="",
                reference_range="12.0 - 16.0",
            )
            db.session.add_all([
                f_corr,
                f_lab,
                ExtractedField(
                    document_id=d4.document_id,
                    field_category="hospital",
                    field_name="hospital_name",
                    field_label="Hospital",
                    extracted_value="Small Clinic",
                ),
                VerificationCase(
                    document_id=d2.document_id,
                    reviewer_id=self.rev_id,
                    previous_status="pending",
                    decision="rejected",
                    created_at=d2.upload_timestamp + timedelta(hours=6),
                ),
                DuplicateRecord(
                    document_id=d2.document_id,
                    matched_document_id=d1.document_id,
                    match_type="exact_sha256",
                    similarity_percentage=100.0,
                    is_cross_patient_duplicate=True,
                ),
            ])
            db.session.flush()
            db.session.add(FieldCorrectionHistory(
                field_id=f_corr.field_id,
                old_value="RPT-00",
                new_value="RPT-101",
                changed_by=self.rev_id,
                reason="OCR typo fix",
            ))
            db.session.commit()

            inst = get_institution_analytics(min_sample_size=3)
            # Policy disclaimer & sample-size governance checks
            self.assertIn("do not establish that an institution is committing fraud", inst["governance"]["non_fraud_disclaimer"].lower())
            self.assertEqual(inst["governance"]["min_sample_size"], 3)
            self.assertEqual(inst["governance"]["verified_documents"], 2)

            hosp_map = {h["name"]: h for h in inst["hospitals"]}
            lab_map = {l["name"]: l for l in inst["laboratories"]}

            self.assertIn("Apollo Hospital", hosp_map)
            apollo = hosp_map["Apollo Hospital"]
            self.assertEqual(apollo["total_reports"], 3)
            self.assertTrue(apollo["sample_sufficient"])
            self.assertEqual(apollo["pending_reports"], 1)
            self.assertEqual(apollo["correction_events"], 1)
            self.assertTrue(apollo["repeated_quality_issues"])
            self.assertGreater(apollo["avg_verification_tat_hours"], 0)

            small = hosp_map["Small Clinic"]
            self.assertEqual(small["total_reports"], 1)
            self.assertFalse(small["sample_sufficient"])
            self.assertIn("Insufficient Sample", small["sample_status_label"])

            citycare = lab_map["CityCare Diagnostics"]
            self.assertEqual(citycare["extracted_count"], 2)
            self.assertEqual(citycare["failed_count"], 1)
            self.assertGreater(citycare["avg_processing_seconds"], 0)
            self.assertEqual(citycare["duplicate_events"], 2)

            # Missing info, corrections, duplicate trends & test anomalies
            self.assertGreaterEqual(inst["missing_info_stats"]["docs_with_missing_fields"], 1)
            self.assertEqual(inst["correction_stats"]["total_field_corrections"], 1)
            self.assertEqual(len(inst["duplicate_trends"]["daily"]["labels"]), 14)
            self.assertEqual(sum(inst["duplicate_trends"]["monthly"]["total_duplicates"]), 1)
            self.assertIn("Hemoglobin", inst["test_anomaly_stats"]["labels"])

            # Verified-only filter
            ver_inst = get_institution_analytics(verified_only=True, min_sample_size=3)
            self.assertEqual(ver_inst["governance"]["total_documents"], 2)

        # HTTP endpoint RBAC & rendering checks
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_id
            sess["role"] = "patient"
        resp_pat = self.client.get("/analytics/api/institutions")
        self.assertEqual(resp_pat.status_code, 403)

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.rev_id
            sess["role"] = "reviewer"
        resp_api = self.client.get("/analytics/api/institutions?min_sample_size=3")
        self.assertEqual(resp_api.status_code, 200)
        payload = resp_api.get_json()
        self.assertTrue(payload["success"])
        self.assertIn("institution_alerts", payload["data"]["quality_issues"])

        resp_html = self.client.get("/analytics")
        self.assertEqual(resp_html.status_code, 200)
        html_text = resp_html.get_data(as_text=True)
        self.assertIn("Hospital &amp; Laboratory Administrative Analytics (Module 11)", html_text)
        self.assertIn("do not establish that an institution is committing fraud", html_text.lower())


if __name__ == "__main__":
    unittest.main()
