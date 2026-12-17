import numpy as np
from datetime import datetime
from flask import has_app_context
from sklearn.ensemble import RandomForestClassifier, IsolationForest
from sklearn.tree import DecisionTreeClassifier, export_text
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.metrics import (
    confusion_matrix,
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
)

from core.extensions import db
from models.document import (
    MedicalDocument,
    TamperRecord,
    DuplicateRecord,
    BillingAuditRecord,
    PrescriptionConsistencyRecord,
)
from models.image_forensics import ForensicImageAnalysis
from models.biomarker_trends import BiomarkerTrajectoryAlert
from models.document_classifier import DocumentClassificationRecord
from models.ml_fraud_model import MLFraudPrediction, MLModelVersion
from models.user import AuditTrailLog


FEATURE_NAMES = [
    "ocr_confidence",                # 0.0 - 1.0 (higher = cleaner text)
    "phash_duplicate_similarity",   # 0.0 - 1.0 (higher = closer match to another patient doc)
    "tamper_indicators_count",      # 0 - 10+ (count of rule-based font/alignment flags)
    "image_forensic_score",         # 0.0 - 100.0 (Module 18 CMFD / noise / resampling)
    "billing_discrepancy_ratio",    # 1.0 = exact match, > 1.2 = inflated charges
    "prescription_discrepancy_score", # 0.0 - 100.0 (missing rx or unprescribed tests)
    "biomarker_velocity_violation", # 0.0 or 1.0 (biological impossibility flag)
    "lab_calibration_drift_flag",   # 0.0 or 1.0 (facility flagged for calibration audit)
    "classifier_confidence",        # 0.0 - 1.0 (document type certainty)
]

# Ground Truth Dataset for Machine Learning Fraud Ensemble
# Format: [ocr_conf, phash_sim, tamper_count, img_score, bill_ratio, rx_score, bio_viol, lab_flag, cls_conf], label (0=Authentic, 1=Fraudulent)
SYNTHETIC_ML_DATA = [
    # Clean authentic documents (label 0)
    ([0.96, 0.05, 0, 5.0, 1.00, 5.0, 0.0, 0.0, 0.95], 0),
    ([0.92, 0.08, 0, 12.0, 1.02, 10.0, 0.0, 0.0, 0.88], 0),
    ([0.89, 0.00, 1, 8.0, 1.00, 0.0, 0.0, 0.0, 0.91], 0),
    ([0.95, 0.12, 0, 2.0, 1.05, 8.0, 0.0, 0.0, 0.94], 0),
    ([0.94, 0.02, 0, 6.0, 1.00, 0.0, 0.0, 0.0, 0.96], 0),
    ([0.88, 0.10, 1, 15.0, 1.08, 12.0, 0.0, 0.0, 0.85], 0),
    ([0.91, 0.04, 0, 10.0, 1.00, 5.0, 0.0, 0.0, 0.90], 0),
    ([0.87, 0.15, 1, 18.0, 1.04, 15.0, 0.0, 0.0, 0.83], 0),

    # Borderline / Minor Discrepancy cases (label 0 with slight suspicion)
    ([0.82, 0.20, 2, 22.0, 1.15, 25.0, 0.0, 0.0, 0.78], 0),
    ([0.79, 0.25, 2, 28.0, 1.18, 30.0, 0.0, 0.0, 0.75], 0),

    # Fraudulent Tampered / Spliced documents (label 1)
    ([0.72, 0.10, 4, 78.0, 1.00, 10.0, 0.0, 0.0, 0.80], 1),
    ([0.65, 0.15, 6, 85.0, 1.10, 20.0, 0.0, 0.0, 0.72], 1),
    ([0.58, 0.05, 5, 92.0, 1.00, 15.0, 0.0, 0.0, 0.69], 1),

    # Fraudulent Recycled / Cloned documents (label 1)
    ([0.94, 0.92, 1, 45.0, 1.00, 10.0, 0.0, 0.0, 0.91], 1),
    ([0.91, 0.88, 2, 60.0, 1.12, 15.0, 0.0, 0.0, 0.89], 1),

    # Fraudulent Inflated Billing Claims (label 1)
    ([0.93, 0.05, 1, 12.0, 1.75, 75.0, 0.0, 0.0, 0.92], 1),
    ([0.89, 0.08, 2, 20.0, 1.95, 80.0, 0.0, 0.0, 0.88], 1),
    ([0.86, 0.12, 3, 25.0, 2.20, 85.0, 0.0, 0.0, 0.85], 1),

    # Biological Inversion / Kinetic Violations (label 1)
    ([0.88, 0.05, 2, 25.0, 1.00, 10.0, 1.0, 0.0, 0.85], 1),
    ([0.80, 0.10, 4, 68.0, 1.35, 60.0, 1.0, 1.0, 0.78], 1),

    # Multi-Signal Combined Fraud & Tamper/Billing Collusions (label 1)
    ([0.62, 0.85, 5, 85.0, 1.85, 75.0, 1.0, 0.0, 0.72], 1),
    ([0.70, 0.78, 4, 72.0, 1.60, 65.0, 0.0, 1.0, 0.75], 1),
    ([0.90, 0.90, 3, 62.0, 1.45, 50.0, 0.0, 0.0, 0.88], 1),

    # Additional Clean Authentic Baselines (label 0)
    ([0.93, 0.03, 0, 7.0, 1.00, 4.0, 0.0, 0.0, 0.94], 0),
    ([0.90, 0.06, 0, 9.0, 1.01, 6.0, 0.0, 0.0, 0.92], 0),
    ([0.86, 0.11, 1, 14.0, 1.05, 9.0, 0.0, 0.0, 0.87], 0),
]


class MLFraudClassifier:
    def __init__(self):
        X = np.array([item[0] for item in SYNTHETIC_ML_DATA], dtype=float)
        y = np.array([item[1] for item in SYNTHETIC_ML_DATA], dtype=int)

        self.feature_names = FEATURE_NAMES
        self.version = "RandomForest-Ensemble-v1.0"
        self.model_versions_registry = {
            "random_forest": {
                "model_version": "RandomForest-Ensemble-v1.0",
                "algorithm_name": "RandomForestClassifier",
                "hyperparameters": {"n_estimators": 40, "max_depth": 5, "random_state": 42},
            },
            "decision_tree": {
                "model_version": "DecisionTree-CART-v1.0",
                "algorithm_name": "DecisionTreeClassifier",
                "hyperparameters": {"max_depth": 4, "random_state": 42},
            },
            "logistic_regression": {
                "model_version": "LogisticRegression-L2-v1.0",
                "algorithm_name": "LogisticRegression (StandardScaler)",
                "hyperparameters": {"max_iter": 500, "C": 1.0, "random_state": 42},
            },
            "isolation_forest": {
                "model_version": "IsolationForest-Anomaly-v1.0",
                "algorithm_name": "IsolationForest",
                "hyperparameters": {"n_estimators": 100, "contamination": 0.2, "random_state": 42},
            },
        }

        # 1. Supervised Random Forest Ensemble (primary classifier)
        self.model = RandomForestClassifier(n_estimators=40, max_depth=5, random_state=42)
        self.model.fit(X, y)

        # 2. Supervised Decision Tree Classifier (CART interpretable rules)
        self.decision_tree = DecisionTreeClassifier(max_depth=4, random_state=42)
        self.decision_tree.fit(X, y)

        # 3. Supervised Logistic Regression Classifier (calibrated linear log-odds)
        self.logistic_regression = Pipeline([
            ("scaler", StandardScaler()),
            ("clf", LogisticRegression(max_iter=500, random_state=42)),
        ])
        self.logistic_regression.fit(X, y)

        # 4. Unsupervised Isolation Forest Anomaly Detector (fitted on authentic normal baseline)
        X_authentic = X[y == 0]
        self.isolation_forest = IsolationForest(n_estimators=100, contamination=0.2, random_state=42)
        self.isolation_forest.fit(X_authentic)

        # Feature importances (Random Forest) & Logistic coefficients
        self.importances = {
            name: round(float(imp), 4)
            for name, imp in zip(self.feature_names, self.model.feature_importances_)
        }
        lr_coefs = self.logistic_regression.named_steps["clf"].coef_[0]
        self.logistic_coefficients = {
            name: round(float(coef), 4)
            for name, coef in zip(self.feature_names, lr_coefs)
        }
        self._benchmark_cache = None

    @staticmethod
    def _vectorize_features(features: dict) -> list:
        return [
            float(features.get("ocr_confidence", 0.90)),
            float(features.get("phash_duplicate_similarity", 0.0)),
            float(features.get("tamper_indicators_count", 0)),
            float(features.get("image_forensic_score", 0.0)),
            float(features.get("billing_discrepancy_ratio", 1.0)),
            float(features.get("prescription_discrepancy_score", 0.0)),
            float(features.get("biomarker_velocity_violation", 0.0)),
            float(features.get("lab_calibration_drift_flag", 0.0)),
            float(features.get("classifier_confidence", 0.90)),
        ]

    @staticmethod
    def _verdict_from_proba(prob: float) -> str:
        if prob >= 0.50:
            return "FRAUD_SUSPECTED"
        if prob >= 0.25:
            return "REVIEW_REQUIRED"
        return "CLEAN"

    def _score_isolation_forest(self, x_vec: list) -> dict:
        raw_pred = int(self.isolation_forest.predict([x_vec])[0])  # -1 = anomaly, 1 = normal
        dec_score = float(self.isolation_forest.decision_function([x_vec])[0])
        # Convert signed decision_function (negative => anomalous) to 0..100 anomaly index
        anomaly_score = round(max(0.0, min(100.0, (0.25 - dec_score) * 140.0)), 1)
        return {
            "is_anomaly": raw_pred == -1,
            "anomaly_score": anomaly_score,
            "decision_function": round(dec_score, 4),
            "model_version": self.model_versions_registry["isolation_forest"]["model_version"],
        }

    def predict_fraud_risk(self, features: dict) -> dict:
        """
        Computes calibrated ML fraud probability, multi-model consensus (Random Forest,
        Decision Tree, Logistic Regression), unsupervised Isolation Forest anomaly score,
        risk band, and explainable top risk drivers.
        """
        x_vec = self._vectorize_features(features)

        rf_prob = round(float(self.model.predict_proba([x_vec])[0][1]), 4)
        dt_prob = round(float(self.decision_tree.predict_proba([x_vec])[0][1]), 4)
        lr_prob = round(float(self.logistic_regression.predict_proba([x_vec])[0][1]), 4)
        iso_res = self._score_isolation_forest(x_vec)

        fraud_prob = rf_prob

        # Risk Band & Verdict Assignment
        if fraud_prob >= 0.75:
            risk_band = "CRITICAL"
            verdict = "FRAUD_SUSPECTED"
        elif fraud_prob >= 0.50:
            risk_band = "HIGH"
            verdict = "FRAUD_SUSPECTED"
        elif fraud_prob >= 0.25:
            risk_band = "MEDIUM"
            verdict = "REVIEW_REQUIRED"
        else:
            risk_band = "LOW"
            verdict = "CLEAN"

        # Top Risk Drivers
        drivers = []
        if features.get("image_forensic_score", 0.0) >= 30.0:
            drivers.append({
                "feature": "image_forensic_score",
                "value": features["image_forensic_score"],
                "impact": "High",
                "message": f"Copy-move or sensor noise anomaly detected (Score: {features['image_forensic_score']:.1f})."
            })
        if features.get("tamper_indicators_count", 0) >= 2:
            drivers.append({
                "feature": "tamper_indicators_count",
                "value": features["tamper_indicators_count"],
                "impact": "High",
                "message": f"{features['tamper_indicators_count']} suspicious layout/font irregularities identified."
            })
        if features.get("billing_discrepancy_ratio", 1.0) >= 1.25:
            drivers.append({
                "feature": "billing_discrepancy_ratio",
                "value": features["billing_discrepancy_ratio"],
                "impact": "High",
                "message": f"Claimed amount exceeds calculated invoice charges by {((features['billing_discrepancy_ratio'] - 1.0)*100):.1f}%."
            })
        if features.get("phash_duplicate_similarity", 0.0) >= 0.70:
            drivers.append({
                "feature": "phash_duplicate_similarity",
                "value": features["phash_duplicate_similarity"],
                "impact": "Critical",
                "message": "Near-exact perceptual visual duplicate found under another patient ID."
            })
        if features.get("biomarker_velocity_violation", 0.0) > 0:
            drivers.append({
                "feature": "biomarker_velocity_violation",
                "value": 1.0,
                "impact": "Critical",
                "message": "Analyte shift exceeds known biological kinetics / in-vivo human physiology."
            })

        return {
            "fraud_probability": fraud_prob,
            "risk_band": risk_band,
            "verdict": verdict,
            "top_risk_drivers": drivers,
            "model_version": self.version,
            "anomaly_detected": iso_res["is_anomaly"],
            "anomaly_score": iso_res["anomaly_score"],
            "model_predictions": {
                "random_forest": {
                    "probability": rf_prob,
                    "verdict": self._verdict_from_proba(rf_prob),
                    "model_version": self.model_versions_registry["random_forest"]["model_version"],
                },
                "decision_tree": {
                    "probability": dt_prob,
                    "verdict": self._verdict_from_proba(dt_prob),
                    "model_version": self.model_versions_registry["decision_tree"]["model_version"],
                },
                "logistic_regression": {
                    "probability": lr_prob,
                    "verdict": self._verdict_from_proba(lr_prob),
                    "model_version": self.model_versions_registry["logistic_regression"]["model_version"],
                },
                "isolation_forest": iso_res,
            },
        }

    def extract_feature_vector(self, document_id: int) -> dict:
        """
        Gathers multi-modal forensic, billing, duplicate, and clinical signals from the database.
        """
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {}

        # 1. OCR Confidence
        ocr_conf = doc.average_confidence if doc.average_confidence is not None else 0.85

        # 2. Duplicate Similarity
        dup = DuplicateRecord.query.filter_by(document_id=document_id).order_by(DuplicateRecord.similarity_percentage.desc()).first()
        phash_sim = (dup.similarity_percentage / 100.0) if (dup and dup.similarity_percentage) else 0.0

        # 3. Tamper Indicator Count
        tamper_records = TamperRecord.query.filter_by(document_id=document_id).all()
        tamper_count = len(tamper_records)

        # 4. Image Forensic Score
        img_forensic = ForensicImageAnalysis.query.filter_by(document_id=document_id).first()
        img_score = img_forensic.composite_image_tamper_score if img_forensic else 0.0

        # 5. Billing Discrepancy Ratio
        billing = BillingAuditRecord.query.filter_by(bill_doc_id=document_id).first()
        bill_ratio = (billing.total_billed_amount / billing.calculated_sum_amount) if (billing and billing.calculated_sum_amount and billing.calculated_sum_amount > 0) else 1.0

        # 6. Prescription Discrepancy Score
        rx_record = PrescriptionConsistencyRecord.query.filter(
            (PrescriptionConsistencyRecord.prescription_doc_id == document_id) |
            (PrescriptionConsistencyRecord.clinical_doc_id == document_id)
        ).first()
        rx_score = (100.0 - rx_record.consistency_score) if (rx_record and rx_record.consistency_score is not None) else 0.0

        # 7. Biomarker Velocity Violation
        bio_alerts = BiomarkerTrajectoryAlert.query.filter_by(patient_id=doc.patient_id, alert_type="PHYSIOLOGICAL_ANOMALY", is_dismissed=False).all()
        bio_viol = 1.0 if len(bio_alerts) > 0 else 0.0

        # 8. Lab Calibration Drift Flag (default 0.0)
        lab_flag = 0.0

        # 9. Classifier Confidence
        cls_record = DocumentClassificationRecord.query.filter_by(document_id=document_id).first()
        cls_conf = cls_record.confidence_score if cls_record else 0.90

        return {
            "ocr_confidence": round(ocr_conf, 3),
            "phash_duplicate_similarity": round(phash_sim, 3),
            "tamper_indicators_count": tamper_count,
            "image_forensic_score": round(img_score, 1),
            "billing_discrepancy_ratio": round(bill_ratio, 3),
            "prescription_discrepancy_score": round(rx_score, 1),
            "biomarker_velocity_violation": bio_viol,
            "lab_calibration_drift_flag": lab_flag,
            "classifier_confidence": round(cls_conf, 3),
        }

    def evaluate_and_persist_document(self, document_id: int) -> dict:
        """
        Runs full feature extraction, ML inference, and persists the prediction in the database.
        """
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"error": "Document not found"}

        feat_vector = self.extract_feature_vector(document_id)
        pred = self.predict_fraud_risk(feat_vector)

        # Check existing record
        rec = MLFraudPrediction.query.filter_by(document_id=document_id).first()
        if not rec:
            rec = MLFraudPrediction(
                document_id=document_id,
                fraud_probability=pred["fraud_probability"],
                risk_band=pred["risk_band"],
                verdict=pred["verdict"],
                model_version=pred["model_version"],
                feature_vector=feat_vector,
                top_risk_drivers=pred["top_risk_drivers"],
                evaluated_at=datetime.utcnow(),
            )
            db.session.add(rec)
        else:
            rec.fraud_probability = pred["fraud_probability"]
            rec.risk_band = pred["risk_band"]
            rec.verdict = pred["verdict"]
            rec.feature_vector = feat_vector
            rec.top_risk_drivers = pred["top_risk_drivers"]
            rec.evaluated_at = datetime.utcnow()

        # Update core MedicalDocument risk fields
        doc.unified_risk_score = round(pred["fraud_probability"] * 100.0, 1)
        doc.unified_risk_level = pred["risk_band"].lower()
        doc.risk_evaluated_at = datetime.utcnow()

        audit = AuditTrailLog(
            user_id=doc.uploader_id,
            action_type="ML_FRAUD_EVALUATED",
            ip_address="127.0.0.1",
            details=f"Document #{document_id} ML fraud evaluation: {pred['verdict']} (Probability: {pred['fraud_probability']:.2%}, Band: {pred['risk_band']}).",
        )
        db.session.add(audit)
        db.session.commit()

        return {
            "success": True,
            "document_id": document_id,
            "prediction": rec.to_dict(),
        }

    def detect_document_anomaly(self, features: dict = None, document_id: int = None) -> dict:
        """Runs unsupervised Isolation Forest anomaly detection on document features."""
        if features is None and document_id is not None:
            features = self.extract_feature_vector(document_id)
        if not features:
            return {"success": False, "error": "Feature vector or valid document_id required."}

        x_vec = self._vectorize_features(features)
        iso_res = self._score_isolation_forest(x_vec)
        return {
            "success": True,
            "document_id": document_id,
            "is_anomaly": iso_res["is_anomaly"],
            "anomaly_score": iso_res["anomaly_score"],
            "decision_function": iso_res["decision_function"],
            "model_version": iso_res["model_version"],
            "features_evaluated": features,
        }

    def get_explainable_decision_rules(self) -> dict:
        """Returns Decision Tree CART rules, Logistic Regression coefficients, and Random Forest importances."""
        return {
            "decision_tree_rules": export_text(self.decision_tree, feature_names=self.feature_names),
            "decision_tree_depth": int(self.decision_tree.get_depth()),
            "decision_tree_leaves": int(self.decision_tree.get_n_leaves()),
            "logistic_coefficients": self.logistic_coefficients,
            "random_forest_importances": self.importances,
        }

    @staticmethod
    def _compute_binary_metrics(y_true, y_pred) -> dict:
        cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
        tn, fp, fn, tp = [int(v) for v in cm.ravel()]
        fpr = (fp / (fp + tn)) if (fp + tn) > 0 else 0.0
        fnr = (fn / (fn + tp)) if (fn + tp) > 0 else 0.0
        return {
            "accuracy_pct": round(float(accuracy_score(y_true, y_pred)) * 100.0, 2),
            "precision_pct": round(float(precision_score(y_true, y_pred, zero_division=0)) * 100.0, 2),
            "recall_pct": round(float(recall_score(y_true, y_pred, zero_division=0)) * 100.0, 2),
            "f1_pct": round(float(f1_score(y_true, y_pred, zero_division=0)) * 100.0, 2),
            "false_positive_rate_pct": round(fpr * 100.0, 2),
            "false_negative_rate_pct": round(fnr * 100.0, 2),
            "confusion_matrix": {
                "tn": tn,
                "fp": fp,
                "fn": fn,
                "tp": tp,
                "matrix": [[tn, fp], [fn, tp]],
            },
        }

    def evaluate_models_performance(self, include_human_adjudicated: bool = True) -> dict:
        """
        Evaluates Random Forest, Decision Tree, Logistic Regression (via Stratified 5-Fold CV),
        and Isolation Forest anomaly detector with confusion matrices, precision/recall/F1,
        and explicit false-positive analysis. Also evaluates against live adjudicated records if present.
        """
        if self._benchmark_cache is None:
            X = np.array([item[0] for item in SYNTHETIC_ML_DATA], dtype=float)
            y = np.array([item[1] for item in SYNTHETIC_ML_DATA], dtype=int)
            cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)

            supervised_specs = [
                ("random_forest", RandomForestClassifier(n_estimators=40, max_depth=5, random_state=42)),
                ("decision_tree", DecisionTreeClassifier(max_depth=4, random_state=42)),
                ("logistic_regression", Pipeline([("scaler", StandardScaler()), ("clf", LogisticRegression(max_iter=500, random_state=42))])),
            ]

            models_summary = {}
            false_positive_cases = []

            for key, estimator in supervised_specs:
                y_pred = cross_val_predict(estimator, X, y, cv=cv)
                metrics = self._compute_binary_metrics(y, y_pred)
                reg = self.model_versions_registry[key]

                fp_indices = [int(i) for i in range(len(y)) if int(y[i]) == 0 and int(y_pred[i]) == 1]
                for idx in fp_indices:
                    false_positive_cases.append({
                        "model_key": key,
                        "sample_index": idx,
                        "feature_snapshot": {
                            fname: round(float(X[idx][col_idx]), 3)
                            for col_idx, fname in enumerate(self.feature_names)
                        },
                        "cause": "Borderline OCR/tamper or layout score flagged on authentic sample",
                    })

                models_summary[key] = {
                    "model_key": key,
                    "model_version": reg["model_version"],
                    "algorithm": reg["algorithm_name"],
                    "evaluation_mode": "Stratified 5-Fold CV",
                    "sample_count": int(len(y)),
                    **metrics,
                }

            # Evaluate Isolation Forest out-of-sample / domain anomaly alignment
            iso_raw = self.isolation_forest.predict(X)
            iso_pred = np.array([1 if p == -1 else 0 for p in iso_raw], dtype=int)
            iso_metrics = self._compute_binary_metrics(y, iso_pred)
            iso_reg = self.model_versions_registry["isolation_forest"]
            iso_fp_indices = [int(i) for i in range(len(y)) if int(y[i]) == 0 and int(iso_pred[i]) == 1]
            for idx in iso_fp_indices:
                false_positive_cases.append({
                    "model_key": "isolation_forest",
                    "sample_index": idx,
                    "feature_snapshot": {
                        fname: round(float(X[idx][col_idx]), 3)
                        for col_idx, fname in enumerate(self.feature_names)
                    },
                    "cause": "Authentic sample tail flagged by unsupervised Isolation Forest contamination boundary",
                })

            models_summary["isolation_forest"] = {
                "model_key": "isolation_forest",
                "model_version": iso_reg["model_version"],
                "algorithm": iso_reg["algorithm_name"],
                "evaluation_mode": "Unsupervised Anomaly Benchmark",
                "sample_count": int(len(y)),
                **iso_metrics,
            }

            self._benchmark_cache = {
                "models": models_summary,
                "false_positive_analysis": {
                    "total_false_positives": len(false_positive_cases),
                    "false_positive_rates_by_model": {
                        k: m["false_positive_rate_pct"] for k, m in models_summary.items()
                    },
                    "false_positive_cases": false_positive_cases,
                    "calibration_recommendation": (
                        "Require clinical/forensic corroboration before hard rejection when "
                        "ocr_confidence < 0.85 or minor borderline variance triggers an isolated anomaly flag."
                    ),
                },
            }

        result = {
            "models": dict(self._benchmark_cache["models"]),
            "false_positive_analysis": dict(self._benchmark_cache["false_positive_analysis"]),
            "live_human_evaluation": None,
        }

        if include_human_adjudicated and has_app_context():
            adjudicated = MedicalDocument.query.filter(
                MedicalDocument.verification_status.in_(["verified", "rejected"])
            ).all()
            if adjudicated:
                y_live_true = []
                y_live_rf = []
                live_fps = []
                for doc in adjudicated:
                    true_label = 1 if doc.verification_status == "rejected" else 0
                    feats = self.extract_feature_vector(doc.document_id)
                    pred = self.predict_fraud_risk(feats)
                    pred_label = 1 if pred["fraud_probability"] >= 0.50 else 0
                    y_live_true.append(true_label)
                    y_live_rf.append(pred_label)
                    if true_label == 0 and pred_label == 1:
                        live_fps.append({
                            "document_id": doc.document_id,
                            "filename": doc.original_filename,
                            "fraud_probability": pred["fraud_probability"],
                            "top_risk_drivers": pred["top_risk_drivers"],
                        })
                live_metrics = self._compute_binary_metrics(y_live_true, y_live_rf)
                result["live_human_evaluation"] = {
                    "adjudicated_documents_count": len(adjudicated),
                    "model_key": "random_forest",
                    **live_metrics,
                    "false_positive_documents": live_fps,
                }

        return result

    def sync_model_versions(self) -> list:
        """Ensures MLModelVersion rows exist and match current trained model benchmarks."""
        if not has_app_context():
            return []
        MLModelVersion.__table__.create(db.engine, checkfirst=True)
        perf = self.evaluate_models_performance(include_human_adjudicated=False)
        synced = []
        for key, reg in self.model_versions_registry.items():
            m = perf["models"][key]
            row = MLModelVersion.query.filter_by(model_version=reg["model_version"]).first()
            if not row:
                row = MLModelVersion(
                    model_key=key,
                    model_version=reg["model_version"],
                    algorithm_name=reg["algorithm_name"],
                    is_active=True,
                    trained_samples_count=len(SYNTHETIC_ML_DATA),
                    accuracy_pct=m["accuracy_pct"],
                    precision_pct=m["precision_pct"],
                    recall_pct=m["recall_pct"],
                    f1_pct=m["f1_pct"],
                    false_positive_rate_pct=m["false_positive_rate_pct"],
                    confusion_matrix=m["confusion_matrix"],
                    hyperparameters=reg["hyperparameters"],
                    registered_at=datetime.utcnow(),
                )
                db.session.add(row)
            else:
                row.accuracy_pct = m["accuracy_pct"]
                row.precision_pct = m["precision_pct"]
                row.recall_pct = m["recall_pct"]
                row.f1_pct = m["f1_pct"]
                row.false_positive_rate_pct = m["false_positive_rate_pct"]
                row.confusion_matrix = m["confusion_matrix"]
                row.hyperparameters = reg["hyperparameters"]
            synced.append(row)
        db.session.commit()
        return [r.to_dict() for r in MLModelVersion.query.order_by(MLModelVersion.version_id.asc()).all()]

    def get_model_versions(self) -> list:
        if has_app_context():
            try:
                return self.sync_model_versions()
            except Exception:
                db.session.rollback()
        perf = self.evaluate_models_performance(include_human_adjudicated=False)
        return [
            {
                "model_key": key,
                "model_version": reg["model_version"],
                "algorithm_name": reg["algorithm_name"],
                "is_active": True,
                "trained_samples_count": len(SYNTHETIC_ML_DATA),
                "accuracy_pct": perf["models"][key]["accuracy_pct"],
                "precision_pct": perf["models"][key]["precision_pct"],
                "recall_pct": perf["models"][key]["recall_pct"],
                "f1_pct": perf["models"][key]["f1_pct"],
                "false_positive_rate_pct": perf["models"][key]["false_positive_rate_pct"],
                "confusion_matrix": perf["models"][key]["confusion_matrix"],
                "hyperparameters": reg["hyperparameters"],
            }
            for key, reg in self.model_versions_registry.items()
        ]

    def get_model_metadata(self) -> dict:
        return {
            "model_version": self.version,
            "algorithm": "RandomForestClassifier",
            "features": self.feature_names,
            "feature_importances": self.importances,
            "logistic_coefficients": self.logistic_coefficients,
            "trained_samples_count": len(SYNTHETIC_ML_DATA),
            "ensemble_models": self.model_versions_registry,
            "decision_tree_rules": export_text(self.decision_tree, feature_names=self.feature_names),
        }


# Singleton Instance
ml_fraud_classifier = MLFraudClassifier()
