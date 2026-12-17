from datetime import datetime
from core.extensions import db


class ABHAProfile(db.Model):
    __tablename__ = "abha_profiles"

    abha_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    abha_number = db.Column(db.String(20), nullable=False, unique=True, index=True)  # Format: 14-1234-5678-9012
    abha_address = db.Column(db.String(100), nullable=False, unique=True)            # Format: user@abdm
    is_verified = db.Column(db.Boolean, nullable=False, default=False)
    kyc_status = db.Column(db.String(30), nullable=False, default="verified")       # 'verified', 'pending', 'rejected'
    full_name = db.Column(db.String(150), nullable=False)
    gender = db.Column(db.String(20), nullable=True)
    date_of_birth = db.Column(db.Date, nullable=True)
    auth_method = db.Column(db.String(30), nullable=False, default="mobile_otp")     # 'aadhaar_otp', 'mobile_otp'
    linked_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    patient = db.relationship("Patient", backref=db.backref("abha_profile", uselist=False, cascade="all, delete-orphan"))

    def to_dict(self):
        return {
            "abha_id": self.abha_id,
            "patient_id": self.patient_id,
            "abha_number": self.abha_number,
            "abha_address": self.abha_address,
            "is_verified": self.is_verified,
            "kyc_status": self.kyc_status,
            "full_name": self.full_name,
            "gender": self.gender,
            "date_of_birth": self.date_of_birth.isoformat() if self.date_of_birth else None,
            "auth_method": self.auth_method,
            "linked_at": self.linked_at.isoformat() if self.linked_at else None,
        }
