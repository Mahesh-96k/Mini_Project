from datetime import datetime, timezone
from core.extensions import db


class DoctorRegistryEntry(db.Model):
    __tablename__ = "doctor_registry_entries"

    doctor_id = db.Column(db.Integer, primary_key=True)
    reg_number = db.Column(db.String(64), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(128), nullable=False, index=True)
    qualification = db.Column(db.String(128), nullable=True)
    specialty = db.Column(db.String(128), nullable=False)
    state_council = db.Column(db.String(64), nullable=False)
    registration_year = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(32), default="Active", nullable=False)  # Active, Suspended, Revoked, Expired
    hospital_affiliation = db.Column(db.String(128), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    def to_dict(self):
        return {
            "doctor_id": self.doctor_id,
            "reg_number": self.reg_number,
            "full_name": self.full_name,
            "qualification": self.qualification,
            "specialty": self.specialty,
            "state_council": self.state_council,
            "registration_year": self.registration_year,
            "status": self.status,
            "hospital_affiliation": self.hospital_affiliation,
        }


class HospitalRegistryEntry(db.Model):
    __tablename__ = "hospital_registry_entries"

    hospital_id = db.Column(db.Integer, primary_key=True)
    rohini_id = db.Column(db.String(32), unique=True, nullable=False, index=True)
    hospital_name = db.Column(db.String(128), nullable=False, index=True)
    facility_type = db.Column(db.String(64), default="General Hospital")
    city = db.Column(db.String(64), nullable=True)
    state = db.Column(db.String(64), nullable=True)
    pincode = db.Column(db.String(16), nullable=True)
    status = db.Column(db.String(32), default="Active", nullable=False)  # Active, Empanelled, Suspended, Blacklisted
    accreditation = db.Column(db.String(64), default="None")  # NABH, NABL, JCI, None
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    def to_dict(self):
        return {
            "hospital_id": self.hospital_id,
            "rohini_id": self.rohini_id,
            "hospital_name": self.hospital_name,
            "facility_type": self.facility_type,
            "city": self.city,
            "state": self.state,
            "pincode": self.pincode,
            "status": self.status,
            "accreditation": self.accreditation,
        }


class RegistryVerificationAudit(db.Model):
    __tablename__ = "registry_verification_audits"

    audit_id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id"), nullable=False, index=True)
    doctor_name_extracted = db.Column(db.String(128), nullable=True)
    doctor_reg_extracted = db.Column(db.String(64), nullable=True)
    doctor_status = db.Column(db.String(32), default="NOT_CHECKED")  # VERIFIED, SUSPENDED, NOT_FOUND, MISMATCH
    hospital_name_extracted = db.Column(db.String(128), nullable=True)
    rohini_id_extracted = db.Column(db.String(32), nullable=True)
    hospital_status = db.Column(db.String(32), default="NOT_CHECKED")  # VERIFIED, BLACKLISTED, SUSPENDED, NOT_FOUND
    fraud_risk_score = db.Column(db.Float, default=0.0)
    verification_notes = db.Column(db.Text, nullable=True)
    verified_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    document = db.relationship("MedicalDocument", backref=db.backref("registry_audit", uselist=False))

    def to_dict(self):
        return {
            "audit_id": self.audit_id,
            "document_id": self.document_id,
            "doctor_name_extracted": self.doctor_name_extracted,
            "doctor_reg_extracted": self.doctor_reg_extracted,
            "doctor_status": self.doctor_status,
            "hospital_name_extracted": self.hospital_name_extracted,
            "rohini_id_extracted": self.rohini_id_extracted,
            "hospital_status": self.hospital_status,
            "fraud_risk_score": self.fraud_risk_score,
            "verification_notes": self.verification_notes,
            "verified_at": self.verified_at.isoformat() if self.verified_at else None,
        }
