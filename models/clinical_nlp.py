from datetime import datetime
from core.extensions import db


class ClinicalNLPEntity(db.Model):
    __tablename__ = "clinical_nlp_entities"

    entity_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    entity_category = db.Column(db.String(50), nullable=False)  # DIAGNOSIS, MEDICATION, DOSAGE_SIG, OBSERVATION, ANATOMICAL_SITE, PROVIDER
    entity_text = db.Column(db.String(255), nullable=False)
    start_char = db.Column(db.Integer, nullable=True)
    end_char = db.Column(db.Integer, nullable=True)
    confidence = db.Column(db.Float, nullable=False, default=1.0)
    standard_code = db.Column(db.String(50), nullable=True)  # e.g., ICD-10 / LOINC / RxNorm
    attributes_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    document = db.relationship("MedicalDocument", backref=db.backref("clinical_entities", cascade="all, delete-orphan", lazy="dynamic"))

    def to_dict(self):
        return {
            "entity_id": self.entity_id,
            "document_id": self.document_id,
            "entity_category": self.entity_category,
            "entity_text": self.entity_text,
            "start_char": self.start_char,
            "end_char": self.end_char,
            "confidence": round(self.confidence, 3) if self.confidence is not None else 1.0,
            "standard_code": self.standard_code,
            "attributes": self.attributes_json or {},
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
