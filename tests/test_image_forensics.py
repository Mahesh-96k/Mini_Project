"""
Unit and Integration Tests for Module 18:
Advanced Image Forensics (Copy-Move Forgery, Noise Inconsistency, Resampling, Heatmaps)
"""

import os
import json
import shutil
import tempfile
import unittest
from datetime import datetime, date
import cv2
import numpy as np
from flask import Flask

from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, TamperRecord
from models.image_forensics import ForensicImageAnalysis
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.image_forensics_routes import forensics_bp
from services.image_forensics_service import (
    detect_copy_move_forgery,
    detect_noise_variance_inconsistency,
    detect_resampling_artifacts,
    perform_advanced_image_forensics,
)


class TestImageForensics(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        template_dir = os.path.join(base_dir, "templates")
        static_dir = os.path.join(base_dir, "static")

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "image-forensics-test-secret-key-18"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)

        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(forensics_bp)

        @self.app.route("/")
        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Users
            self.u_doctor = User(
                username="dr_vision",
                email="vision@meditrust.test",
                full_name="Dr. Forensic Vision",
                role="doctor",
                is_active=True,
            )
            self.u_doctor.set_password("DoctorPass123!")

            self.u_pat_a = User(
                username="patient_vision_a",
                email="pat_vision_a@meditrust.test",
                full_name="Patient Vision A",
                role="patient",
                is_active=True,
            )
            self.u_pat_a.set_password("PatientPass123!")

            self.u_pat_b = User(
                username="patient_vision_b",
                email="pat_vision_b@meditrust.test",
                full_name="Patient Vision B",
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
                full_name="Patient Vision A",
                global_pid="PAT-VIS-001",
                date_of_birth=date(1982, 4, 10),
                gender="male",
            )
            self.pat_b = Patient(
                user_id=self.pat_b_uid,
                full_name="Patient Vision B",
                global_pid="PAT-VIS-002",
                date_of_birth=date(1991, 10, 5),
                gender="female",
            )
            db.session.add_all([self.pat_a, self.pat_b])
            db.session.commit()

            self.pat_a_id = self.pat_a.patient_id
            self.pat_b_id = self.pat_b.patient_id

            # Generate synthetic clean test report image
            self.clean_img_path = os.path.join(self.temp_dir, "clean_lab_report.png")
            clean_img = np.full((600, 600, 3), 255, dtype=np.uint8)
            # Add normal text headers
            cv2.putText(clean_img, "METROPOLIS CLINICAL LABS", (50, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
            cv2.putText(clean_img, "Hemoglobin: 14.2 g/dL", (50, 180), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
            cv2.putText(clean_img, "Serum Creatinine: 0.9 mg/dL", (50, 240), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
            cv2.imwrite(self.clean_img_path, clean_img)

            # Generate synthetic tampered report image (with copy-move cloned signature stamp)
            self.cloned_img_path = os.path.join(self.temp_dir, "cloned_tampered_report.png")
            cloned_img = clean_img.copy()
            # Draw distinct high-texture stamp
            stamp_patch = np.zeros((80, 80, 3), dtype=np.uint8)
            cv2.circle(stamp_patch, (40, 40), 30, (0, 0, 255), 2)
            cv2.putText(stamp_patch, "AUTH", (15, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 2)
            
            # Place stamp at (100, 350)
            cloned_img[350:430, 100:180] = stamp_patch
            # Clone exact same stamp at (350, 350) - Copy-Move Forgery
            cloned_img[350:430, 350:430] = stamp_patch
            cv2.imwrite(self.cloned_img_path, cloned_img)

            # Seed clean document in DB
            self.doc_clean = MedicalDocument(
                patient_id=self.pat_a_id,
                uploader_id=self.doctor_id,
                original_filename="clean_lab_report.png",
                stored_filename="clean_01.png",
                file_path=self.clean_img_path,
                file_size_bytes=os.path.getsize(self.clean_img_path),
                mime_type="image/png",
                sha256_hash="hash_clean_vision_01",
            )
            # Seed tampered document in DB
            self.doc_cloned = MedicalDocument(
                patient_id=self.pat_a_id,
                uploader_id=self.doctor_id,
                original_filename="cloned_tampered_report.png",
                stored_filename="cloned_01.png",
                file_path=self.cloned_img_path,
                file_size_bytes=os.path.getsize(self.cloned_img_path),
                mime_type="image/png",
                sha256_hash="hash_cloned_vision_01",
            )
            db.session.add_all([self.doc_clean, self.doc_cloned])
            db.session.commit()

            self.doc_clean_id = self.doc_clean.document_id
            self.doc_cloned_id = self.doc_cloned.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_detect_copy_move_clean_vs_cloned(self):
        """Test ORB feature matching detects cloned patch on forged image, but not on clean image."""
        img_clean = cv2.imread(self.clean_img_path)
        img_cloned = cv2.imread(self.cloned_img_path)

        res_clean = detect_copy_move_forgery(img_clean)
        self.assertFalse(res_clean["detected"])

        res_cloned = detect_copy_move_forgery(img_cloned)
        self.assertTrue(res_cloned["detected"])
        self.assertGreaterEqual(res_cloned["match_count"], 5)
        self.assertGreater(len(res_cloned["bounding_boxes"]), 0)

    def test_02_noise_variance_inconsistency(self):
        """Test sensor noise residual analysis returns valid variance metrics."""
        img = cv2.imread(self.clean_img_path)
        noise_res = detect_noise_variance_inconsistency(img)
        self.assertIn("score", noise_res)
        self.assertIn("detected", noise_res)
        self.assertIn("median_variance", noise_res)
        self.assertIsInstance(noise_res["score"], float)

    def test_03_resampling_periodic_artifacts(self):
        """Test resampling artifact detector runs and returns score."""
        img = cv2.imread(self.clean_img_path)
        resamp_res = detect_resampling_artifacts(img)
        self.assertIn("detected", resamp_res)
        self.assertIn("score", resamp_res)

    def test_04_perform_advanced_image_forensics_clean_doc(self):
        """Test full forensic analysis pipeline on authentic clean medical document."""
        with self.app.app_context():
            res = perform_advanced_image_forensics(self.doc_clean_id)
            self.assertTrue(res["success"])
            self.assertFalse(res["copy_move_detected"])
            self.assertEqual(res["tamper_risk_level"], "low")

            # Check database persistence
            analysis = ForensicImageAnalysis.query.filter_by(document_id=self.doc_clean_id).first()
            self.assertIsNotNone(analysis)
            self.assertEqual(analysis.tamper_risk_level, "low")

    def test_05_perform_advanced_image_forensics_spliced_doc(self):
        """Test full forensic analysis on forged document flags copy-move and persists TamperRecord."""
        with self.app.app_context():
            res = perform_advanced_image_forensics(self.doc_cloned_id)
            self.assertTrue(res["success"])
            self.assertTrue(res["copy_move_detected"])
            self.assertIn(res["tamper_risk_level"], ["high", "critical"])

            # Check TamperRecord was created
            records = TamperRecord.query.filter_by(document_id=self.doc_cloned_id, detection_type="ADVANCED_IMAGE_FORENSICS").all()
            self.assertGreater(len(records), 0)
            self.assertIn("Cloned copy-move region detected", records[0].evidence_description)

            # Check heatmap file created
            base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
            heatmap_full = os.path.join(base_dir, "static", res["heatmap_relative_path"])
            self.assertTrue(os.path.exists(heatmap_full))

    def test_06_rest_api_and_html_view(self):
        """Test HTML cockpit view and JSON REST API endpoint."""
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        # HTML Cockpit View
        resp_html = self.client.get(f"/forensics/image/{self.doc_cloned_id}")
        self.assertEqual(resp_html.status_code, 200)
        self.assertIn(b"Advanced Image Forensics Cockpit", resp_html.data)

        # JSON API Endpoint
        resp_api = self.client.get(f"/forensics/api/image/{self.doc_cloned_id}")
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data["analyzed"])
        self.assertTrue(data["analysis"]["copy_move_detected"])

    def test_07_rbac_document_forensics_access(self):
        """Test RBAC controls on document image forensics views."""
        # Patient A (owner) can view
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_a_uid
            sess["role"] = "patient"
        resp_own = self.client.get(f"/forensics/image/{self.doc_clean_id}")
        self.assertEqual(resp_own.status_code, 200)

        # Patient B cannot view Patient A's document forensics (403)
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat_b_uid
            sess["role"] = "patient"
        resp_other = self.client.get(f"/forensics/image/{self.doc_clean_id}")
        self.assertEqual(resp_other.status_code, 403)


if __name__ == "__main__":
    unittest.main()
