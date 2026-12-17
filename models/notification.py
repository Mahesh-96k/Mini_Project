from datetime import datetime
from core.extensions import db


class Notification(db.Model):
    __tablename__ = "notifications"

    notif_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(50), nullable=False, default="system")  # 'processing_complete', 'duplicate_found', 'tampering_flagged', 'pending_verification', 'system'
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    link_url = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref("notifications", cascade="all, delete-orphan", lazy="dynamic"))

    VALID_CATEGORIES = [
        "processing_complete",
        "duplicate_found",
        "tampering_flagged",
        "pending_verification",
        "verification_decision",
        "critical_lab_result",
        "system",
    ]

    def to_dict(self):
        return {
            "notif_id": self.notif_id,
            "user_id": self.user_id,
            "title": self.title,
            "message": self.message,
            "category": self.category,
            "is_read": self.is_read,
            "link_url": self.link_url,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<Notification #{self.notif_id} user={self.user_id} cat='{self.category}' read={self.is_read}>"
