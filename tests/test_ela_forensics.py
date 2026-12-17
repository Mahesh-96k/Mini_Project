import os
import shutil
import tempfile
import unittest
from datetime import date, datetime
import cv2
import numpy as np

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, TamperRecord
from models.ela_forensics import ELAForensicRecord
from services.ela_service import (
    compute_ela,
    detect_splice_boundaries,
    generate_color_ela_heatmap,
    run_deep_ela_tamper_analysis,
)


class TestELAForensics(unittest.TestCase):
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

        self.temp_dir = tempfile.mkdtemp()

        with self.app.app_context():
            db.create_all()

            # Seed test users
            self.doctor = User(
                username="dr_ela_forensics",
                email="doctor_ela@meditrust.org",
                full_name="Dr. ELA Forensic Specialist",
                role="doctor",
                is_active=True,
            )
            self.doctor.set_password("DoctorPass123!")

            self.patient_user = User(
                username="pat_ela_forensics",
                email="patient_ela@meditrust.org",
                full_name="Robert ELA Patient",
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
                full_name="Robert ELA Patient",
                global_pid="PAT-ELA-001",
                date_of_birth=date(1988, 9, 12),
                gender="male",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_id = self.patient.patient_id

            # Create synthetic clean document image
            self.clean_img_path = os.path.join(self.temp_dir, "clean_lab_report.png")
            clean_img = np.full((600, 600, 3), 255, dtype=np.uint8)
            cv2.putText(clean_img, "APOLLO DIAGNOSTICS LABORATORY", (50, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
            cv2.putText(clean_img, "Hemoglobin: 13.8 g/dL", (50, 160), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
            cv2.putText(clean_img, "Fasting Blood Sugar: 92 mg/dL", (50, 220), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
            cv2.imwrite(self.clean_img_path, clean_img)

            # Create synthetic spliced document image (with inserted high-contrast JPEG patch)
            self.spliced_img_path = os.path.join(self.temp_dir, "spliced_lab_report.png")
            spliced_img = clean_img.copy()
            # Draw artificially spliced patch with sharp noise
            patch = np.random.randint(0, 180, (120, 120, 3), dtype=np.uint8)
            cv2.putText(patch, "ALTERED", (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
            spliced_img[300:420, 200:320] = patch
            cv2.imwrite(self.spliced_img_path, spliced_img)

            # Seed clean document in DB
            self.doc_clean = MedicalDocument(
                patient_id=self.patient_id,
                uploader_id=self.doctor_id,
                original_filename="clean_lab_report.png",
                stored_filename="clean_ela_01.png",
                file_path=self.clean_img_path,
                file_size_bytes=os.path.getsize(self.clean_img_path),
                mime_type="image/png",
                sha256_hash="hash_clean_ela_001",
                document_type="lab_report",
            )
            # Seed spliced document in DB
            self.doc_spliced = MedicalDocument(
                patient_id=self.patient_id,
                uploader_id=self.doctor_id,
                original_filename="spliced_lab_report.png",
                stored_filename="spliced_ela_01.png",
                file_path=self.spliced_img_path,
                file_size_bytes=os.path.getsize(self.spliced_img_path),
                mime_type="image/png",
                sha256_hash="hash_spliced_ela_001",
                document_type="lab_report",
            )
            db.session.add_all([self.doc_clean, self.doc_spliced])
            db.session.commit()

            self.doc_clean_id = self.doc_clean.document_id
            self.doc_spliced_id = self.doc_spliced.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_compute_ela_metrics(self):
        """Test compute_ela calculates valid pixel difference image and metrics."""
        img = cv2.imread(self.clean_img_path)
        diff, mean_err, max_err = compute_ela(img, quality=90, scale=20)
        self.assertIsNotNone(diff)
        self.assertEqual(diff.shape, img.shape)
        self.assertGreaterEqual(max_err, mean_err)
        self.assertGreaterEqual(mean_err, 0.0)

    def test_02_detect_splice_boundaries_clean(self):
        """Test detect_splice_boundaries returns false for clean document without paste-up."""
        img = cv2.imread(self.clean_img_path)
        res = detect_splice_boundaries(img)
        self.assertIn("detected", res)
        self.assertIn("anomalous_blocks", res)
        self.assertFalse(res["detected"])

    def test_03_detect_splice_boundaries_spliced(self):
        """Test detect_splice_boundaries catches artificial high-contrast spliced patch."""
        img = cv2.imread(self.spliced_img_path)
        res = detect_splice_boundaries(img)
        self.assertTrue(res["detected"])
        self.assertGreaterEqual(res["anomalous_blocks"], 4)

    def test_04_generate_color_ela_heatmap(self):
        """Test generate_color_ela_heatmap produces a 3-channel JET colormap."""
        img = cv2.imread(self.clean_img_path)
        diff, _, _ = compute_ela(img, quality=90, scale=20)
        heatmap = generate_color_ela_heatmap(diff)
        self.assertIsNotNone(heatmap)
        self.assertEqual(len(heatmap.shape), 3)
        self.assertEqual(heatmap.shape[2], 3)

    def test_05_run_deep_ela_tamper_analysis_clean_doc(self):
        """Test full pipeline on authentic document confirms low anomaly score."""
        with self.app.app_context():
            res = run_deep_ela_tamper_analysis(self.doc_clean_id)
            self.assertTrue(res["success"])
            self.assertFalse(res["analysis"]["is_tampered"])
            self.assertLess(res["analysis"]["anomaly_score"], 45.0)

            # Check DB record
            rec = ELAForensicRecord.query.filter_by(document_id=self.doc_clean_id).first()
            self.assertIsNotNone(rec)
            self.assertFalse(rec.is_tampered)

            # No high-severity tamper record created for clean document
            tamper = TamperRecord.query.filter_by(document_id=self.doc_clean_id, detection_type="image_ela").first()
            self.assertIsNone(tamper)

    def test_06_run_deep_ela_tamper_analysis_spliced_doc(self):
        """Test full pipeline on spliced document detects tampering and creates TamperRecord."""
        with self.app.app_context():
            res = run_deep_ela_tamper_analysis(self.doc_spliced_id)
            self.assertTrue(res["success"])
            self.assertTrue(res["analysis"]["is_tampered"])
            self.assertGreaterEqual(res["analysis"]["anomaly_score"], 45.0)

            # Check DB record
            rec = ELAForensicRecord.query.filter_by(document_id=self.doc_spliced_id).first()
            self.assertIsNotNone(rec)
            self.assertTrue(rec.is_tampered)

            # TamperRecord created in DB
            tamper = TamperRecord.query.filter_by(document_id=self.doc_spliced_id, detection_type="image_ela").first()
            self.assertIsNotNone(tamper)
            self.assertEqual(tamper.severity, "high")

    def test_07_ela_routes_and_rbac(self):
        """Test web routes, dashboard views, REST APIs, and RBAC security."""
        # 1. Unauthenticated access redirects
        resp_unauth = self.client.get(f"/ela/inspect/{self.doc_clean_id}")
        self.assertEqual(resp_unauth.status_code, 302)

        # 2. Login as Doctor
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        resp_inspect = self.client.get(f"/ela/inspect/{self.doc_clean_id}")
        self.assertEqual(resp_inspect.status_code, 200)
        self.assertIn(b"Error Level Analysis (ELA) Forensics", resp_inspect.data)

        # 3. Trigger re-scan POST
        resp_scan = self.client.post(f"/ela/scan/{self.doc_clean_id}", follow_redirects=True)
        self.assertEqual(resp_scan.status_code, 200)

        # 4. JSON API scan
        resp_api = self.client.get(f"/ela/api/scan/{self.doc_clean_id}")
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data.get("success"))
        self.assertIn("analysis", data)


if __name__ == "__main__":
    unittest.main()
