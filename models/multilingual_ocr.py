import json
from datetime import datetime, timezone
from core.extensions import db


class MultilingualOCRRecord(db.Model):
    __tablename__ = "multilingual_ocr_records"

    record_id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id"), nullable=False, index=True)
    detected_languages = db.Column(db.String(128), default="English")
    primary_language = db.Column(db.String(32), default="eng")
    script_distribution = db.Column(db.Text, default="{}")  # JSON: {"latin": 80.0, "devanagari": 20.0}
    original_vernacular_text = db.Column(db.Text, nullable=True)
    translated_normalized_text = db.Column(db.Text, nullable=True)
    extracted_vernacular_concepts = db.Column(db.Text, default="[]")  # JSON: list of extracted concepts
    processed_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    document = db.relationship("MedicalDocument", backref=db.backref("multilingual_record", uselist=False))

    def get_script_distribution(self):
        try:
            return json.loads(self.script_distribution) if self.script_distribution else {}
        except Exception:
            return {}

    def get_extracted_concepts(self):
        try:
            return json.loads(self.extracted_vernacular_concepts) if self.extracted_vernacular_concepts else []
        except Exception:
            return []

    def to_dict(self):
        return {
            "record_id": self.record_id,
            "document_id": self.document_id,
            "detected_languages": self.detected_languages,
            "primary_language": self.primary_language,
            "script_distribution": self.get_script_distribution(),
            "original_vernacular_text": self.original_vernacular_text,
            "translated_normalized_text": self.translated_normalized_text,
            "extracted_vernacular_concepts": self.get_extracted_concepts(),
            "processed_at": self.processed_at.isoformat() if self.processed_at else None,
        }
