"""
Biomarker Trend Analysis & Clinical Trajectory Alert Models
Tracks longitudinal patient biomarker trajectories and alerts on acute shifts,
physiological impossibilities, and forensic data fabrications.
"""

from datetime import datetime
from core.extensions import db


class BiomarkerTrajectoryAlert(db.Model):
    __tablename__ = "biomarker_trajectory_alerts"

    alert_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False, index=True)
    analyte_name = db.Column(db.String(100), nullable=False, index=True)
    alert_type = db.Column(db.String(50), nullable=False)  # 'RAPID_DETERIORATION', 'SUSPICIOUS_DATA_INVERSION', 'PHYSIOLOGICAL_ANOMALY', 'OUT_OF_RANGE_SPIKE'
    severity = db.Column(db.String(30), default="high", nullable=False)  # 'critical', 'high', 'medium', 'info'
    initial_value = db.Column(db.Float, nullable=False)
    latest_value = db.Column(db.Float, nullable=False)
    velocity_per_day = db.Column(db.Float, nullable=False)  # change in value per 24 hours
    clinical_interpretation = db.Column(db.Text, nullable=False)
    is_dismissed = db.Column(db.Boolean, default=False, nullable=False)
    detected_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    patient = db.relationship("Patient", backref=db.backref("trajectory_alerts", cascade="all, delete-orphan", lazy="dynamic"))

    def to_dict(self):
        return {
            "alert_id": self.alert_id,
            "patient_id": self.patient_id,
            "analyte_name": self.analyte_name,
            "alert_type": self.alert_type,
            "severity": self.severity,
            "initial_value": self.initial_value,
            "latest_value": self.latest_value,
            "velocity_per_day": round(self.velocity_per_day, 3),
            "clinical_interpretation": self.clinical_interpretation,
            "is_dismissed": self.is_dismissed,
            "detected_at": self.detected_at.isoformat() if self.detected_at else None,
        }
