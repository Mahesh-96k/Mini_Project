"""
Medical Terminology & Coding Normalization Models
Supports LOINC (Laboratory Observations), ICD-10 (Diagnoses),
SNOMED-CT (Clinical Concepts), and RxNorm (Medications).
"""

from datetime import datetime
from core.extensions import db


class MedicalConceptMapping(db.Model):
    __tablename__ = "medical_concept_mappings"

    concept_id = db.Column(db.Integer, primary_key=True)
    raw_term = db.Column(db.String(255), nullable=False, index=True)
    canonical_name = db.Column(db.String(255), nullable=False, index=True)
    standard_system = db.Column(db.String(50), nullable=False, index=True)  # 'LOINC', 'ICD-10', 'RxNorm', 'SNOMED-CT'
    code = db.Column(db.String(50), nullable=False, index=True)
    display_name = db.Column(db.String(255), nullable=False)
    category = db.Column(db.String(50), nullable=False)  # 'lab_test', 'diagnosis', 'medication', 'procedure'
    reference_unit = db.Column(db.String(50), nullable=True)
    reference_range = db.Column(db.String(100), nullable=True)
    confidence = db.Column(db.Float, default=1.0)
    is_verified = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "concept_id": self.concept_id,
            "raw_term": self.raw_term,
            "canonical_name": self.canonical_name,
            "standard_system": self.standard_system,
            "code": self.code,
            "display_name": self.display_name,
            "category": self.category,
            "reference_unit": self.reference_unit,
            "reference_range": self.reference_range,
            "confidence": self.confidence,
            "is_verified": self.is_verified,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class DocumentCodeTag(db.Model):
    __tablename__ = "document_code_tags"

    tag_id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id"), nullable=False, index=True)
    field_id = db.Column(db.Integer, db.ForeignKey("extracted_fields.field_id"), nullable=True)
    concept_id = db.Column(db.Integer, db.ForeignKey("medical_concept_mappings.concept_id"), nullable=True)
    code_system = db.Column(db.String(50), nullable=False)  # 'LOINC', 'ICD-10', 'RxNorm'
    code = db.Column(db.String(50), nullable=False)
    display_name = db.Column(db.String(255), nullable=False)
    matched_text = db.Column(db.String(255), nullable=False)
    match_confidence = db.Column(db.Float, default=1.0)
    tag_type = db.Column(db.String(50), nullable=False)  # 'lab', 'diagnosis', 'medication'
    tagged_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    concept = db.relationship("MedicalConceptMapping", backref="document_tags")

    def to_dict(self):
        return {
            "tag_id": self.tag_id,
            "document_id": self.document_id,
            "field_id": self.field_id,
            "concept_id": self.concept_id,
            "code_system": self.code_system,
            "code": self.code,
            "display_name": self.display_name,
            "matched_text": self.matched_text,
            "match_confidence": round(self.match_confidence, 3),
            "tag_type": self.tag_type,
            "tagged_at": self.tagged_at.isoformat() if self.tagged_at else None,
        }
