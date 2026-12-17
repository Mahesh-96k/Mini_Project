from datetime import datetime
from core.extensions import db


class LabFacility(db.Model):
    __tablename__ = "lab_facilities"

    facility_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(150), unique=True, nullable=False, index=True)
    license_number = db.Column(db.String(80), nullable=True)
    accreditation_status = db.Column(db.String(50), default="NABL_ACCREDITED", nullable=False)  # 'NABL_ACCREDITED', 'CAP_ACCREDITED', 'PROVISIONAL', 'SUSPENDED'
    city = db.Column(db.String(80), nullable=True)
    state = db.Column(db.String(80), nullable=True)
    contact_email = db.Column(db.String(120), nullable=True)
    quality_score = db.Column(db.Float, default=95.0, nullable=False)  # 0.0 - 100.0
    total_reports_processed = db.Column(db.Integer, default=0, nullable=False)
    total_flags_count = db.Column(db.Integer, default=0, nullable=False)
    is_trusted = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            "facility_id": self.facility_id,
            "name": self.name,
            "license_number": self.license_number,
            "accreditation_status": self.accreditation_status,
            "city": self.city,
            "state": self.state,
            "contact_email": self.contact_email,
            "quality_score": round(self.quality_score, 1),
            "total_reports_processed": self.total_reports_processed,
            "total_flags_count": self.total_flags_count,
            "is_trusted": self.is_trusted,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<LabFacility #{self.facility_id}: {self.name} [{self.quality_score}%]>"


class LabDeltaCheckLog(db.Model):
    __tablename__ = "lab_delta_check_logs"

    check_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False, index=True)
    current_document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    previous_document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True)
    biomarker_name = db.Column(db.String(100), nullable=False)
    current_value = db.Column(db.Float, nullable=False)
    previous_value = db.Column(db.Float, nullable=True)
    unit = db.Column(db.String(30), nullable=True)
    hours_elapsed = db.Column(db.Float, nullable=True)
    delta_percentage = db.Column(db.Float, nullable=True)  # Signed percent shift
    is_delta_violation = db.Column(db.Boolean, default=False, nullable=False)
    violation_severity = db.Column(db.String(20), default="normal", nullable=False)  # 'normal', 'warning', 'critical'
    clinical_note = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    patient = db.relationship("Patient", backref=db.backref("delta_checks", cascade="all, delete-orphan", lazy="dynamic"))
    current_document = db.relationship("MedicalDocument", foreign_keys=[current_document_id])
    previous_document = db.relationship("MedicalDocument", foreign_keys=[previous_document_id])

    def to_dict(self):
        return {
            "check_id": self.check_id,
            "patient_id": self.patient_id,
            "current_document_id": self.current_document_id,
            "previous_document_id": self.previous_document_id,
            "biomarker_name": self.biomarker_name,
            "current_value": self.current_value,
            "previous_value": self.previous_value,
            "unit": self.unit,
            "hours_elapsed": round(self.hours_elapsed, 1) if self.hours_elapsed is not None else None,
            "delta_percentage": round(self.delta_percentage, 1) if self.delta_percentage is not None else None,
            "is_delta_violation": self.is_delta_violation,
            "violation_severity": self.violation_severity,
            "clinical_note": self.clinical_note,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<LabDeltaCheckLog #{self.check_id}: {self.biomarker_name} delta={self.delta_percentage}% [{self.violation_severity}]>"
