from datetime import datetime
from core.extensions import db


class FHIRExportLog(db.Model):
    __tablename__ = "fhir_export_logs"

    log_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False, index=True)
    fhir_resource_type = db.Column(db.String(50), nullable=False, default="Bundle")
    fhir_bundle_json = db.Column(db.JSON, nullable=False)
    exported_by_user_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    exported_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    document = db.relationship("MedicalDocument", backref=db.backref("fhir_exports", cascade="all, delete-orphan", lazy="dynamic"))
    patient = db.relationship("Patient", backref="fhir_exports")
    exporter = db.relationship("User", foreign_keys=[exported_by_user_id])

    def to_dict(self):
        return {
            "log_id": self.log_id,
            "document_id": self.document_id,
            "patient_id": self.patient_id,
            "fhir_resource_type": self.fhir_resource_type,
            "exported_by_user_id": self.exported_by_user_id,
            "exported_at": self.exported_at.isoformat() if self.exported_at else None,
        }
