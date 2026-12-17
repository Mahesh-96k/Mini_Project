import json
from datetime import datetime, timezone
from core.extensions import db


class XAIExplanationRecord(db.Model):
    __tablename__ = "xai_explanation_records"

    explanation_id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id"), nullable=False, index=True)
    base_value = db.Column(db.Float, default=10.0)  # Population baseline risk
    final_predicted_risk = db.Column(db.Float, default=0.0)
    feature_attributions = db.Column(db.Text, default="[]")  # JSON: list of feature attribution dicts
    decision_tree_path = db.Column(db.Text, default="[]")  # JSON: list of step strings
    clinical_narrative = db.Column(db.Text, nullable=True)
    generated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    document = db.relationship("MedicalDocument", backref=db.backref("xai_explanation", uselist=False))

    def get_attributions(self):
        try:
            return json.loads(self.feature_attributions) if self.feature_attributions else []
        except Exception:
            return []

    def get_decision_path(self):
        try:
            return json.loads(self.decision_tree_path) if self.decision_tree_path else []
        except Exception:
            return []

    def to_dict(self):
        return {
            "explanation_id": self.explanation_id,
            "document_id": self.document_id,
            "base_value": self.base_value,
            "final_predicted_risk": round(self.final_predicted_risk, 1),
            "feature_attributions": self.get_attributions(),
            "decision_tree_path": self.get_decision_path(),
            "clinical_narrative": self.clinical_narrative,
            "generated_at": self.generated_at.isoformat() if self.generated_at else None,
        }
