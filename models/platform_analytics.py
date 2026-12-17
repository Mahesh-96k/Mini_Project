from datetime import datetime, timezone
from core.extensions import db


class ReviewerSLALog(db.Model):
    __tablename__ = "reviewer_sla_logs"

    log_id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id"), nullable=False, index=True)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    assigned_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    resolved_at = db.Column(db.DateTime, nullable=True)
    turnaround_hours = db.Column(db.Float, default=0.0)
    sla_threshold_hours = db.Column(db.Float, default=24.0)
    sla_status = db.Column(db.String(32), default="MET")  # 'MET', 'BREACHED', 'PENDING'
    resolution_action = db.Column(db.String(32), default="PENDING")  # 'VERIFIED', 'REJECTED', 'PENDING'

    document = db.relationship("MedicalDocument", backref=db.backref("sla_logs", lazy="dynamic"))
    reviewer = db.relationship("User", foreign_keys=[reviewer_id])

    def to_dict(self):
        return {
            "log_id": self.log_id,
            "document_id": self.document_id,
            "reviewer_id": self.reviewer_id,
            "assigned_at": self.assigned_at.isoformat() if self.assigned_at else None,
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
            "turnaround_hours": round(self.turnaround_hours, 2),
            "sla_threshold_hours": self.sla_threshold_hours,
            "sla_status": self.sla_status,
            "resolution_action": self.resolution_action,
        }
