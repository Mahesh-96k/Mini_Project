"""
Advanced Image Forensics Models
Supports Copy-Move Splicing, Noise Variance Inconsistency,
Resampling Artifact Localization, and Multi-Channel Heatmaps.
"""

from datetime import datetime
from core.extensions import db


class ForensicImageAnalysis(db.Model):
    __tablename__ = "forensic_image_analyses"

    analysis_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    copy_move_matches_count = db.Column(db.Integer, default=0, nullable=False)
    copy_move_detected = db.Column(db.Boolean, default=False, nullable=False)
    noise_inconsistency_score = db.Column(db.Float, default=0.0, nullable=False)  # 0.0 - 100.0
    resampling_detected = db.Column(db.Boolean, default=False, nullable=False)
    composite_image_tamper_score = db.Column(db.Float, default=0.0, nullable=False)  # 0.0 - 100.0
    tamper_risk_level = db.Column(db.String(30), default="low", nullable=False)  # 'low', 'medium', 'high', 'critical'
    forensic_heatmap_relative_path = db.Column(db.String(500), nullable=True)
    detected_regions_json = db.Column(db.Text, nullable=True)
    analysis_details_json = db.Column(db.Text, nullable=True)
    analyzed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    document = db.relationship("MedicalDocument", backref=db.backref("forensic_image_analyses", cascade="all, delete-orphan", lazy="dynamic"))

    def to_dict(self):
        return {
            "analysis_id": self.analysis_id,
            "document_id": self.document_id,
            "copy_move_matches_count": self.copy_move_matches_count,
            "copy_move_detected": self.copy_move_detected,
            "noise_inconsistency_score": round(self.noise_inconsistency_score, 2),
            "resampling_detected": self.resampling_detected,
            "composite_image_tamper_score": round(self.composite_image_tamper_score, 2),
            "tamper_risk_level": self.tamper_risk_level,
            "forensic_heatmap_relative_path": self.forensic_heatmap_relative_path,
            "analyzed_at": self.analyzed_at.isoformat() if self.analyzed_at else None,
        }
