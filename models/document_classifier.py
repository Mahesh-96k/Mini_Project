from datetime import datetime
from core.extensions import db


class DocumentClassificationRecord(db.Model):
    __tablename__ = "document_classification_records"

    record_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    predicted_type = db.Column(db.String(50), nullable=False)
    confidence_score = db.Column(db.Float, nullable=False, default=0.0)  # 0.0 - 1.0
    second_predicted_type = db.Column(db.String(50), nullable=True)
    second_confidence = db.Column(db.Float, nullable=True, default=0.0)
    features_matched = db.Column(db.JSON, nullable=True)
    scores_distribution = db.Column(db.JSON, nullable=True)
    is_confirmed = db.Column(db.Boolean, default=False, nullable=False)
    is_overridden = db.Column(db.Boolean, default=False, nullable=False)
    confirmed_type = db.Column(db.String(50), nullable=True)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    classified_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    reviewed_at = db.Column(db.DateTime, nullable=True)

    document = db.relationship("MedicalDocument", backref=db.backref("classification_record", uselist=False, cascade="all, delete-orphan"))
    reviewer = db.relationship("User", foreign_keys=[reviewer_id])

    def to_dict(self):
        return {
            "record_id": self.record_id,
            "document_id": self.document_id,
            "predicted_type": self.predicted_type,
            "confidence_score": round(self.confidence_score, 4) if self.confidence_score is not None else 0.0,
            "second_predicted_type": self.second_predicted_type,
            "second_confidence": round(self.second_confidence, 4) if self.second_confidence is not None else 0.0,
            "features_matched": self.features_matched or [],
            "scores_distribution": self.scores_distribution or {},
            "is_confirmed": self.is_confirmed,
            "is_overridden": self.is_overridden,
            "confirmed_type": self.confirmed_type,
            "reviewer_id": self.reviewer_id,
            "classified_at": self.classified_at.isoformat() if self.classified_at else None,
            "reviewed_at": self.reviewed_at.isoformat() if self.reviewed_at else None,
        }
