from datetime import datetime
from core.extensions import db


class ELAForensicRecord(db.Model):
    __tablename__ = "ela_forensic_records"

    record_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    mean_error_level = db.Column(db.Float, nullable=False, default=0.0)
    max_error_level = db.Column(db.Float, nullable=False, default=0.0)
    anomaly_score = db.Column(db.Float, nullable=False, default=0.0)  # 0.0 - 100.0
    is_tampered = db.Column(db.Boolean, nullable=False, default=False)
    tampered_regions_count = db.Column(db.Integer, nullable=False, default=0)
    heatmap_path = db.Column(db.String(300), nullable=True)
    analyzed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    document = db.relationship("MedicalDocument", backref=db.backref("ela_record", uselist=False, cascade="all, delete-orphan"))

    def to_dict(self):
        return {
            "record_id": self.record_id,
            "document_id": self.document_id,
            "mean_error_level": round(self.mean_error_level, 3) if self.mean_error_level is not None else 0.0,
            "max_error_level": round(self.max_error_level, 3) if self.max_error_level is not None else 0.0,
            "anomaly_score": round(self.anomaly_score, 2) if self.anomaly_score is not None else 0.0,
            "is_tampered": self.is_tampered,
            "tampered_regions_count": self.tampered_regions_count,
            "heatmap_path": self.heatmap_path,
            "analyzed_at": self.analyzed_at.isoformat() if self.analyzed_at else None,
        }
