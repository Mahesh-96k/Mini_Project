import os
import unittest
from datetime import date, datetime
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, TamperRecord
from models.ml_fraud_model import MLFraudPrediction
from services.ml_fraud_service import ml_fraud_classifier


class TestMLFraudClassifier(unittest.TestCase):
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

        with self.app.app_context():
            db.create_all()

            # Seed test users
            self.doctor = User(
                username="dr_ml_eval",
                email="doctor_ml@meditrust.org",
                full_name="Dr. Algorithm Auditor",
                role="doctor",
                is_active=True,
            )
            self.doctor.set_password("DoctorPass123!")

            self.patient_user = User(
                username="pat_ml_eval",
                email="patient_ml@meditrust.org",
                full_name="Jane ML Patient",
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
                full_name="Jane ML Patient",
                global_pid="PAT-ML-001",
                date_of_birth=date(1990, 7, 14),
                gender="female",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_id = self.patient.patient_id

            # Seed sample document
            self.doc_clean = MedicalDocument(
                patient_id=self.patient_id,
                uploader_id=self.doctor_id,
                original_filename="authentic_cbc_report.pdf",
                stored_filename="auth_cbc_01.pdf",
                file_path="/tmp/authentic_cbc_report.pdf",
                file_size_bytes=2048,
                mime_type="application/pdf",
                sha256_hash="hash_clean_ml_001",
                average_confidence=0.95,
                document_type="lab_report",
                extracted_text_raw="Complete Blood Count Hemoglobin 14.2 g/dL Normal Range 12-16",
            )
            db.session.add(self.doc_clean)
            db.session.commit()
            self.doc_clean_id = self.doc_clean.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_predict_clean_authentic_document(self):
        """Test clean document feature vector receives low fraud probability and CLEAN verdict."""
        clean_features = {
            "ocr_confidence": 0.95,
            "phash_duplicate_similarity": 0.05,
            "tamper_indicators_count": 0,
            "image_forensic_score": 5.0,
            "billing_discrepancy_ratio": 1.0,
            "prescription_discrepancy_score": 0.0,
            "biomarker_velocity_violation": 0.0,
            "lab_calibration_drift_flag": 0.0,
            "classifier_confidence": 0.95,
        }
        res = ml_fraud_classifier.predict_fraud_risk(clean_features)
        self.assertLess(res["fraud_probability"], 0.30)
        self.assertEqual(res["risk_band"], "LOW")
        self.assertEqual(res["verdict"], "CLEAN")
        self.assertEqual(len(res["top_risk_drivers"]), 0)

    def test_02_predict_tampered_document_high_risk(self):
        """Test tampered document feature vector receives high fraud probability and FRAUD_SUSPECTED verdict."""
        tampered_features = {
            "ocr_confidence": 0.65,
            "phash_duplicate_similarity": 0.10,
            "tamper_indicators_count": 5,
            "image_forensic_score": 88.0,
            "billing_discrepancy_ratio": 1.0,
            "prescription_discrepancy_score": 10.0,
            "biomarker_velocity_violation": 0.0,
            "lab_calibration_drift_flag": 0.0,
            "classifier_confidence": 0.75,
        }
        res = ml_fraud_classifier.predict_fraud_risk(tampered_features)
        self.assertGreaterEqual(res["fraud_probability"], 0.50)
        self.assertIn(res["risk_band"], ("HIGH", "CRITICAL"))
        self.assertEqual(res["verdict"], "FRAUD_SUSPECTED")
        self.assertGreater(len(res["top_risk_drivers"]), 0)

    def test_03_predict_inflated_billing_fraud(self):
        """Test inflated billing features trigger fraud risk and identify billing driver."""
        billing_features = {
            "ocr_confidence": 0.90,
            "phash_duplicate_similarity": 0.05,
            "tamper_indicators_count": 2,
            "image_forensic_score": 15.0,
            "billing_discrepancy_ratio": 2.10,
            "prescription_discrepancy_score": 75.0,
            "biomarker_velocity_violation": 0.0,
            "lab_calibration_drift_flag": 0.0,
            "classifier_confidence": 0.90,
        }
        res = ml_fraud_classifier.predict_fraud_risk(billing_features)
        self.assertGreaterEqual(res["fraud_probability"], 0.50)
        driver_features = [d["feature"] for d in res["top_risk_drivers"]]
        self.assertIn("billing_discrepancy_ratio", driver_features)

    def test_04_feature_vector_extraction_from_db(self):
        """Test automated extraction of 9 tabular features from database state."""
        with self.app.app_context():
            # Add a tamper record for doc
            tamper = TamperRecord(
                document_id=self.doc_clean_id,
                detection_type="font_inconsistency",
                severity="medium",
                confidence_score=0.75,
                evidence_description="Font mismatch on total value",
            )
            db.session.add(tamper)
            db.session.commit()

            features = ml_fraud_classifier.extract_feature_vector(self.doc_clean_id)
            self.assertEqual(features["ocr_confidence"], 0.95)
            self.assertEqual(features["tamper_indicators_count"], 1)
            self.assertIn("image_forensic_score", features)
            self.assertIn("billing_discrepancy_ratio", features)
            self.assertIn("biomarker_velocity_violation", features)

    def test_05_evaluate_and_persist_document(self):
        """Test full pipeline evaluating document, persisting prediction, and updating risk fields."""
        with self.app.app_context():
            res = ml_fraud_classifier.evaluate_and_persist_document(self.doc_clean_id)
            self.assertTrue(res["success"])
            self.assertEqual(res["document_id"], self.doc_clean_id)

            # Check DB record
            pred = MLFraudPrediction.query.filter_by(document_id=self.doc_clean_id).first()
            self.assertIsNotNone(pred)
            self.assertEqual(pred.verdict, "CLEAN")
            self.assertEqual(pred.risk_band, "LOW")

            # Check MedicalDocument unified risk synchronization
            doc = MedicalDocument.query.get(self.doc_clean_id)
            self.assertIsNotNone(doc.unified_risk_score)
            self.assertEqual(doc.unified_risk_level, "low")

            # Check Audit Trail
            audit = AuditTrailLog.query.filter_by(action_type="ML_FRAUD_EVALUATED").first()
            self.assertIsNotNone(audit)

    def test_06_model_metadata_and_feature_importances(self):
        """Test model metadata endpoint returns valid configuration and non-zero importances."""
        meta = ml_fraud_classifier.get_model_metadata()
        self.assertEqual(meta["algorithm"], "RandomForestClassifier")
        self.assertEqual(meta["model_version"], "RandomForest-Ensemble-v1.0")
        self.assertEqual(len(meta["features"]), 9)
        self.assertIn("image_forensic_score", meta["feature_importances"])
        self.assertGreater(sum(meta["feature_importances"].values()), 0.5)

    def test_07_ml_fraud_routes_and_rbac(self):
        """Test web routes, dashboard views, REST APIs, and RBAC security."""
        # 1. Unauthenticated access redirects
        resp_unauth = self.client.get("/ml-fraud/dashboard")
        self.assertEqual(resp_unauth.status_code, 302)

        # 2. Login as Doctor
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        resp_dash = self.client.get("/ml-fraud/dashboard")
        self.assertEqual(resp_dash.status_code, 200)
        self.assertIn(b"Machine Learning Fraud Risk Classification", resp_dash.data)

        # 3. Inspect document view
        resp_inspect = self.client.get(f"/ml-fraud/inspect/{self.doc_clean_id}")
        self.assertEqual(resp_inspect.status_code, 200)
        self.assertIn(b"ML Fraud Risk Audit", resp_inspect.data)

        # 4. REST API predict
        resp_api = self.client.get(f"/ml-fraud/api/predict?doc_id={self.doc_clean_id}")
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data.get("success"))
        self.assertIn("prediction", data)

        # 5. REST API metadata
        resp_meta = self.client.get("/ml-fraud/api/metadata")
        self.assertEqual(resp_meta.status_code, 200)
        meta_data = resp_meta.get_json()
        self.assertTrue(meta_data.get("success"))
        self.assertEqual(meta_data["metadata"]["algorithm"], "RandomForestClassifier")
        self.assertIn("decision_tree", meta_data["metadata"]["ensemble_models"])
        self.assertIn("logistic_regression", meta_data["metadata"]["ensemble_models"])
        self.assertIn("isolation_forest", meta_data["metadata"]["ensemble_models"])

    def test_08_module12_multi_model_performance_versions_and_anomaly(self):
        """Test Decision Tree, Logistic Regression, Isolation Forest, confusion matrix, false-positive analysis & version tracking."""
        from models.ml_fraud_model import MLModelVersion

        tampered_features = {
            "ocr_confidence": 0.62,
            "phash_duplicate_similarity": 0.90,
            "tamper_indicators_count": 5,
            "image_forensic_score": 88.0,
            "billing_discrepancy_ratio": 1.90,
            "prescription_discrepancy_score": 70.0,
            "biomarker_velocity_violation": 1.0,
            "lab_calibration_drift_flag": 0.0,
            "classifier_confidence": 0.72,
        }
        res = ml_fraud_classifier.predict_fraud_risk(tampered_features)
        self.assertIn("model_predictions", res)
        preds = res["model_predictions"]
        self.assertGreaterEqual(preds["random_forest"]["probability"], 0.50)
        self.assertGreaterEqual(preds["decision_tree"]["probability"], 0.50)
        self.assertGreaterEqual(preds["logistic_regression"]["probability"], 0.50)
        self.assertTrue(preds["isolation_forest"]["is_anomaly"])
        self.assertTrue(res["anomaly_detected"])

        rules = ml_fraud_classifier.get_explainable_decision_rules()
        self.assertIn("|---", rules["decision_tree_rules"])
        self.assertEqual(len(rules["logistic_coefficients"]), 9)

        with self.app.app_context():
            doc = MedicalDocument.query.get(self.doc_clean_id)
            doc.verification_status = "verified"
            db.session.commit()

            perf = ml_fraud_classifier.evaluate_models_performance(include_human_adjudicated=True)
            for key in ("random_forest", "decision_tree", "logistic_regression", "isolation_forest"):
                self.assertIn(key, perf["models"])
                m = perf["models"][key]
                self.assertIn("precision_pct", m)
                self.assertIn("recall_pct", m)
                self.assertIn("confusion_matrix", m)
                self.assertEqual(
                    set(m["confusion_matrix"].keys()),
                    {"tn", "fp", "fn", "tp", "matrix"},
                )
            self.assertIn("false_positive_rates_by_model", perf["false_positive_analysis"])
            self.assertIsNotNone(perf["live_human_evaluation"])
            self.assertEqual(perf["live_human_evaluation"]["adjudicated_documents_count"], 1)

            versions = ml_fraud_classifier.get_model_versions()
            self.assertEqual(len(versions), 4)
            self.assertEqual(MLModelVersion.query.count(), 4)

        # Patient RBAC blocked on /api/performance
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_user_id
            sess["role"] = "patient"
        resp_pat_perf = self.client.get("/ml-fraud/api/performance")
        self.assertEqual(resp_pat_perf.status_code, 403)

        # Doctor access allowed for performance, versions, anomaly-detect & dashboard UI
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        resp_perf = self.client.get("/ml-fraud/api/performance")
        self.assertEqual(resp_perf.status_code, 200)
        self.assertTrue(resp_perf.get_json()["success"])

        resp_ver = self.client.get("/ml-fraud/api/versions")
        self.assertEqual(resp_ver.status_code, 200)
        self.assertEqual(len(resp_ver.get_json()["versions"]), 4)

        resp_anom = self.client.post("/ml-fraud/api/anomaly-detect", json={"features": tampered_features})
        self.assertEqual(resp_anom.status_code, 200)
        self.assertTrue(resp_anom.get_json()["is_anomaly"])

        resp_dash = self.client.get("/ml-fraud/dashboard")
        self.assertEqual(resp_dash.status_code, 200)
        dash_html = resp_dash.get_data(as_text=True)
        self.assertIn("Multi-Model Performance Dashboard", dash_html)
        self.assertIn("Confusion Matrix Visualization", dash_html)
        self.assertIn("Model Version Tracking Registry", dash_html)

        resp_insp = self.client.get(f"/ml-fraud/inspect/{self.doc_clean_id}")
        self.assertEqual(resp_insp.status_code, 200)
        self.assertIn("Isolation Forest Anomaly", resp_insp.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
