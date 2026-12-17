"""
Unit and Integration Tests for Module 17:
Longitudinal Biomarker Trend Analysis & Trajectory Alerting
"""

import os
import unittest
from datetime import datetime, date, timedelta
from flask import Flask

from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.biomarker_trends import BiomarkerTrajectoryAlert
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.trend_routes import trend_bp
from services.trend_analysis_service import (
    get_patient_biomarker_history,
    analyze_patient_trends,
    format_chartjs_series,
)


class TestTrendAnalysis(unittest.TestCase):
    def setUp(self):
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        template_dir = os.path.join(base_dir, "templates")
        static_dir = os.path.join(base_dir, "static")

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "trend-analysis-test-secret-key-17"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(trend_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Users
            self.u_doctor = User(
                username="dr_pathologist",
                email="pathologist@meditrust.test",
                full_name="Dr. Pathologist",
                role="doctor",
                is_active=True,
            )
            self.u_doctor.set_password("DoctorPass123!")

            self.u_pat_a = User(
                username="patient_trend_a",
                email="patient_trend_a@meditrust.test",
                full_name="Patient Trend A",
                role="patient",
                is_active=True,
            )
            self.u_pat_a.set_password("PatientPass123!")

            self.u_pat_b = User(
                username="patient_trend_b",
                email="patient_trend_b@meditrust.test",
                full_name="Patient Trend B",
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
                full_name="Patient Trend A",
                global_pid="PAT-TR-001",
                date_of_birth=date(1975, 6, 12),
                gender="male",
            )
            self.pat_b = Patient(
                user_id=self.pat_b_uid,
                full_name="Patient Trend B",
                global_pid="PAT-TR-002",
                date_of_birth=date(1988, 11, 24),
                gender="female",
            )
            db.session.add_all([self.pat_a, self.pat_b])
            db.session.commit()

            self.pat_a_id = self.pat_a.patient_id
            self.pat_b_id = self.pat_b.patient_id

            # Seed 3 Sequential Lab Reports for Patient A across 3 days
            base_time = datetime(2026, 11, 1, 9, 0, 0)
            
            # Document 1 (Day 1 - Baseline)
            self.doc1 = MedicalDocument(
                patient_id=self.pat_a_id,
                uploader_id=self.doctor_id,
                original_filename="Day1_CBC_Renal.pdf",
                stored_filename="day1_cbc.pdf",
                file_path="/fake/path/day1.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="hash_day_01",
                upload_timestamp=base_time,
            )
            # Document 2 (Day 2 - 24 hours later)
            self.doc2 = MedicalDocument(
                patient_id=self.pat_a_id,
                uploader_id=self.doctor_id,
                original_filename="Day2_CBC_Renal.pdf",
                stored_filename="day2_cbc.pdf",
                file_path="/fake/path/day2.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="hash_day_02",
                upload_timestamp=base_time + timedelta(days=1),
            )
            # Document 3 (Day 3 - 48 hours later)
            self.doc3 = MedicalDocument(
                patient_id=self.pat_a_id,
                uploader_id=self.doctor_id,
                original_filename="Day3_CBC_Renal.pdf",
                stored_filename="day3_cbc.pdf",
                file_path="/fake/path/day3.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="hash_day_03",
                upload_timestamp=base_time + timedelta(days=2),
            )
            db.session.add_all([self.doc1, self.doc2, self.doc3])
            db.session.commit()

            self.doc1_id = self.doc1.document_id
            self.doc2_id = self.doc2.document_id
            self.doc3_id = self.doc3.document_id

            # Seed Biomarkers:
            # Hemoglobin: Normal progression [14.5 -> 14.2 -> 14.0]
            f_hb1 = ExtractedField(document_id=self.doc1_id, field_category="lab_test", field_name="hb", field_label="Hemoglobin", extracted_value="14.5", unit="g/dL")
            f_hb2 = ExtractedField(document_id=self.doc2_id, field_category="lab_test", field_name="hb", field_label="Hemoglobin", extracted_value="14.2", unit="g/dL")
            f_hb3 = ExtractedField(document_id=self.doc3_id, field_category="lab_test", field_name="hb", field_label="Hemoglobin", extracted_value="14.0", unit="g/dL")

            # Fasting Glucose: Constant exact repetition [112.5 -> 112.5 -> 112.5] (Forensic copy-paste indicator)
            f_glu1 = ExtractedField(document_id=self.doc1_id, field_category="lab_test", field_name="fbs", field_label="Fasting Blood Sugar", extracted_value="112.5", unit="mg/dL")
            f_glu2 = ExtractedField(document_id=self.doc2_id, field_category="lab_test", field_name="fbs", field_label="Fasting Blood Sugar", extracted_value="112.5", unit="mg/dL")
            f_glu3 = ExtractedField(document_id=self.doc3_id, field_category="lab_test", field_name="fbs", field_label="Fasting Blood Sugar", extracted_value="112.5", unit="mg/dL")

            # Creatinine: Rapid Spiking Deterioration [0.9 -> 1.8 -> 2.9]
            f_cr1 = ExtractedField(document_id=self.doc1_id, field_category="lab_test", field_name="creatinine", field_label="Serum Creatinine", extracted_value="0.9", unit="mg/dL")
            f_cr2 = ExtractedField(document_id=self.doc2_id, field_category="lab_test", field_name="creatinine", field_label="Serum Creatinine", extracted_value="1.8", unit="mg/dL")
            f_cr3 = ExtractedField(document_id=self.doc3_id, field_category="lab_test", field_name="creatinine", field_label="Serum Creatinine", extracted_value="2.9", unit="mg/dL")

            db.session.add_all([f_hb1, f_hb2, f_hb3, f_glu1, f_glu2, f_glu3, f_cr1, f_cr2, f_cr3])
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_chronological_series_collection(self):
        """Test chronological collection and canonical normalization of biomarkers."""
        with self.app.app_context():
            history = get_patient_biomarker_history(self.pat_a_id)
            self.assertIn("Hemoglobin", history)
            self.assertIn("Glucose, Fasting", history)
            self.assertIn("Creatinine, Serum", history)

            hb_points = history["Hemoglobin"]
            self.assertEqual(len(hb_points), 3)
            self.assertEqual([p["value"] for p in hb_points], [14.5, 14.2, 14.0])

    def test_02_detect_physiological_velocity_violation(self):
        """Test detection of biologically impossible rate-of-change (e.g. Potassium shift of 4.5 in 1 hour)."""
        with self.app.app_context():
            # Add acute impossible potassium crash to Doc 2
            f_k1 = ExtractedField(document_id=self.doc1_id, field_category="lab_test", field_name="potassium", field_label="Serum Potassium", extracted_value="4.2", unit="mmol/L")
            f_k2 = ExtractedField(document_id=self.doc2_id, field_category="lab_test", field_name="potassium", field_label="Serum Potassium", extracted_value="8.8", unit="mmol/L")
            db.session.add_all([f_k1, f_k2])
            db.session.commit()

            res = analyze_patient_trends(self.pat_a_id)
            alerts = res["alerts"]
            anomaly_alert = next((a for a in alerts if a["alert_type"] == "PHYSIOLOGICAL_ANOMALY" and a["analyte_name"] == "Potassium, Serum"), None)
            
            self.assertIsNotNone(anomaly_alert)
            self.assertEqual(anomaly_alert["severity"], "critical")
            self.assertGreater(anomaly_alert["velocity_per_day"], 2.0)

    def test_03_detect_rapid_clinical_deterioration(self):
        """Test detection of critical biomarker rapidly deteriorating above reference limit."""
        with self.app.app_context():
            res = analyze_patient_trends(self.pat_a_id)
            alerts = res["alerts"]
            det_alerts = [a for a in alerts if a["alert_type"] == "RAPID_DETERIORATION" and a["analyte_name"] == "Creatinine, Serum"]

            self.assertGreater(len(det_alerts), 0)
            latest_det = det_alerts[-1]
            self.assertEqual(latest_det["severity"], "high")
            self.assertEqual(latest_det["latest_value"], 2.9)

    def test_04_detect_suspicious_data_inversion_repetition(self):
        """Test detection of suspicious copy-pasted identical values across multiple reports."""
        with self.app.app_context():
            res = analyze_patient_trends(self.pat_a_id)
            alerts = res["alerts"]
            inversion_alert = next((a for a in alerts if a["alert_type"] == "SUSPICIOUS_DATA_INVERSION" and a["analyte_name"] == "Glucose, Fasting"), None)

            self.assertIsNotNone(inversion_alert)
            self.assertEqual(inversion_alert["initial_value"], 112.5)
            self.assertEqual(inversion_alert["latest_value"], 112.5)

    def test_05_chartjs_series_formatting(self):
        """Test formatting of time-series data for Chart.js visualization."""
        with self.app.app_context():
            chart = format_chartjs_series(self.pat_a_id, "Hemoglobin")
            self.assertEqual(chart["analyte"], "Hemoglobin")
            self.assertEqual(chart["count"], 3)
            self.assertEqual(len(chart["labels"]), 3)
            self.assertEqual(chart["values"], [14.5, 14.2, 14.0])
            self.assertEqual(chart["ref_low"], 12.0)
            self.assertEqual(chart["ref_high"], 17.5)

    def test_06_dismiss_trajectory_alert(self):
        """Test dismissing an alert."""
        with self.app.app_context():
            analyze_patient_trends(self.pat_a_id)
            alert = BiomarkerTrajectoryAlert.query.filter_by(patient_id=self.pat_a_id).first()
            self.assertIsNotNone(alert)
            alert_id = alert.alert_id

        # Doctor logs in and dismisses
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        resp = self.client.post(f"/trends/dismiss/{alert_id}")
        self.assertEqual(resp.status_code, 302)

        with self.app.app_context():
            dismissed_alert = BiomarkerTrajectoryAlert.query.get(alert_id)
            self.assertTrue(dismissed_alert.is_dismissed)

    def test_07_rbac_patient_trend_access(self):
        """Test patient RBAC access controls on longitudinal biomarker dashboards."""
        # Doctor can access Patient A
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"
        resp_doc = self.client.get(f"/trends/patient/{self.pat_a_id}")
        self.assertEqual(resp_doc.status_code, 200)

        # Patient A can access own trends
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_a_uid
            sess["role"] = "patient"
        resp_own = self.client.get(f"/trends/patient/{self.pat_a_id}")
        self.assertEqual(resp_own.status_code, 200)

        # Patient B cannot access Patient A's trends (403)
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_b_uid
            sess["role"] = "patient"
        resp_other = self.client.get(f"/trends/patient/{self.pat_a_id}")
        self.assertEqual(resp_other.status_code, 403)


if __name__ == "__main__":
    unittest.main()
