from datetime import datetime
from core.extensions import db


class MLFraudPrediction(db.Model):
    __tablename__ = "ml_fraud_predictions"

    prediction_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    fraud_probability = db.Column(db.Float, nullable=False, default=0.0)  # 0.0 - 1.0
    risk_band = db.Column(db.String(30), nullable=False, default="LOW")  # LOW, MEDIUM, HIGH, CRITICAL
    verdict = db.Column(db.String(50), nullable=False, default="CLEAN")  # CLEAN, REVIEW_REQUIRED, FRAUD_SUSPECTED
    model_version = db.Column(db.String(50), nullable=False, default="RandomForest-Ensemble-v1.0")
    feature_vector = db.Column(db.JSON, nullable=True)
    top_risk_drivers = db.Column(db.JSON, nullable=True)
    evaluated_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    document = db.relationship("MedicalDocument", backref=db.backref("ml_fraud_prediction", uselist=False, cascade="all, delete-orphan"))

    def to_dict(self):
        return {
            "prediction_id": self.prediction_id,
            "document_id": self.document_id,
            "fraud_probability": round(self.fraud_probability, 4) if self.fraud_probability is not None else 0.0,
            "risk_band": self.risk_band,
            "verdict": self.verdict,
            "model_version": self.model_version,
            "feature_vector": self.feature_vector or {},
            "top_risk_drivers": self.top_risk_drivers or [],
            "evaluated_at": self.evaluated_at.isoformat() if self.evaluated_at else None,
        }


class MLModelVersion(db.Model):
    """Tracks trained AI/ML fraud and anomaly model versions and benchmark metrics."""

    __tablename__ = "ml_model_versions"

    version_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    model_key = db.Column(db.String(50), nullable=False, index=True)  # 'random_forest', 'decision_tree', 'logistic_regression', 'isolation_forest'
    model_version = db.Column(db.String(64), nullable=False, unique=True)
    algorithm_name = db.Column(db.String(80), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    trained_samples_count = db.Column(db.Integer, nullable=False, default=0)
    accuracy_pct = db.Column(db.Float, nullable=False, default=0.0)
    precision_pct = db.Column(db.Float, nullable=False, default=0.0)
    recall_pct = db.Column(db.Float, nullable=False, default=0.0)
    f1_pct = db.Column(db.Float, nullable=False, default=0.0)
    false_positive_rate_pct = db.Column(db.Float, nullable=False, default=0.0)
    confusion_matrix = db.Column(db.JSON, nullable=True)
    hyperparameters = db.Column(db.JSON, nullable=True)
    registered_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            "version_id": self.version_id,
            "model_key": self.model_key,
            "model_version": self.model_version,
            "algorithm_name": self.algorithm_name,
            "is_active": self.is_active,
            "trained_samples_count": self.trained_samples_count,
            "accuracy_pct": round(self.accuracy_pct or 0.0, 2),
            "precision_pct": round(self.precision_pct or 0.0, 2),
            "recall_pct": round(self.recall_pct or 0.0, 2),
            "f1_pct": round(self.f1_pct or 0.0, 2),
            "false_positive_rate_pct": round(self.false_positive_rate_pct or 0.0, 2),
            "confusion_matrix": self.confusion_matrix or {},
            "hyperparameters": self.hyperparameters or {},
            "registered_at": self.registered_at.isoformat() if self.registered_at else None,
        }
