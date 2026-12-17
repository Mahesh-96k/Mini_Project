import secrets
from datetime import datetime, timezone, timedelta
from core.extensions import db


class PatientConsentDirective(db.Model):
    __tablename__ = "patient_consent_directives"

    consent_id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id"), nullable=False, index=True)
    requester_entity = db.Column(db.String(128), nullable=False)
    purpose = db.Column(db.String(64), nullable=False)  # 'INSURANCE_CLAIM', 'SECOND_OPINION', 'RESEARCH', 'TREATMENT'
    document_ids = db.Column(db.String(256), default="ALL")  # 'ALL' or comma-separated e.g. '1,4,7'
    access_token = db.Column(db.String(128), unique=True, nullable=False, index=True)
    status = db.Column(db.String(32), default="ACTIVE", nullable=False)  # 'ACTIVE', 'REVOKED', 'EXPIRED'
    valid_from = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    valid_until = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    patient = db.relationship("Patient", backref=db.backref("consent_directives", lazy="dynamic"))
    access_logs = db.relationship("ConsentAccessLog", backref="directive", cascade="all, delete-orphan", lazy="dynamic")

    @classmethod
    def generate_token(cls):
        return f"meditrust_tok_{secrets.token_urlsafe(32)}"

    def is_valid(self):
        now = datetime.now(timezone.utc)
        valid_until_tz = self.valid_until
        if hasattr(valid_until_tz, "tzinfo") and valid_until_tz.tzinfo is None:
            valid_until_tz = valid_until_tz.replace(tzinfo=timezone.utc)

        if self.status != "ACTIVE":
            return False
        if now > valid_until_tz:
            self.status = "EXPIRED"
            db.session.commit()
            return False
        return True

    def permits_document(self, doc_id: int):
        if not self.is_valid():
            return False
        if self.document_ids == "ALL":
            return True
        allowed_ids = [int(i.strip()) for i in self.document_ids.split(",") if i.strip().isdigit()]
        return doc_id in allowed_ids

    def to_dict(self):
        return {
            "consent_id": self.consent_id,
            "patient_id": self.patient_id,
            "requester_entity": self.requester_entity,
            "purpose": self.purpose,
            "document_ids": self.document_ids,
            "access_token": self.access_token,
            "status": self.status,
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "valid_until": self.valid_until.isoformat() if self.valid_until else None,
            "is_valid": self.is_valid(),
        }


class ConsentAccessLog(db.Model):
    __tablename__ = "consent_access_logs"

    log_id = db.Column(db.Integer, primary_key=True)
    consent_id = db.Column(db.Integer, db.ForeignKey("patient_consent_directives.consent_id"), nullable=False, index=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id"), nullable=True)
    accessor_ip = db.Column(db.String(64), default="127.0.0.1")
    accessor_agent = db.Column(db.String(256), nullable=True)
    action = db.Column(db.String(32), default="VIEW")  # 'VIEW', 'DOWNLOAD', 'FHIR_EXPORT', 'DENIED'
    accessed_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    def to_dict(self):
        return {
            "log_id": self.log_id,
            "consent_id": self.consent_id,
            "document_id": self.document_id,
            "accessor_ip": self.accessor_ip,
            "action": self.action,
            "accessed_at": self.accessed_at.isoformat() if self.accessed_at else None,
        }
