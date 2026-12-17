from datetime import datetime
from core.extensions import db


class MedicalDocument(db.Model):
    __tablename__ = "medical_documents"

    document_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False, index=True)
    uploader_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="RESTRICT"), nullable=False, index=True)
    document_type = db.Column(db.String(50), nullable=False, default="lab_report")  # 'lab_report', 'prescription', 'bill', 'discharge_summary'
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(255), unique=True, nullable=False)
    file_path = db.Column(db.String(500), nullable=False)
    file_size_bytes = db.Column(db.Integer, nullable=False)
    mime_type = db.Column(db.String(100), nullable=False)
    sha256_hash = db.Column(db.String(64), nullable=False, index=True)
    phash = db.Column(db.String(64), nullable=True, index=True)
    upload_status = db.Column(db.String(30), nullable=False, default="uploaded")  # 'uploaded', 'quarantined', 'rejected'
    processing_status = db.Column(db.String(30), nullable=False, default="pending")  # 'pending', 'processing', 'extracted', 'failed'
    processing_error = db.Column(db.Text, nullable=True)
    ocr_method = db.Column(db.String(50), nullable=True)  # 'PyMuPDF', 'Tesseract OCR', 'Hybrid'
    average_confidence = db.Column(db.Float, default=0.0)  # 0.0 - 1.0 (stored as fraction)
    extracted_text_raw = db.Column(db.Text, nullable=True)
    page_count = db.Column(db.Integer, default=1)
    upload_timestamp = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    # Dashboard & Legacy Schema Compatibility Columns
    internal_reference = db.Column(db.String(100), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=True)
    report_number = db.Column(db.String(100), nullable=True)
    report_date = db.Column(db.String(100), nullable=True)
    stored_file_name = db.Column(db.String(255), nullable=True)
    file_sha256 = db.Column(db.String(64), nullable=True)
    uploaded_by = db.Column(db.Integer, nullable=True)
    hospital_id = db.Column(db.Integer, nullable=True)

    # Tampering & Fraud Detection Summary (Module 4 & 10)
    tamper_risk_level = db.Column(db.String(30), default="low", nullable=True)  # 'low', 'medium', 'high', 'critical'
    tamper_risk_score = db.Column(db.Float, default=0.0, nullable=True)  # 0.0 - 100.0
    tamper_scan_timestamp = db.Column(db.DateTime, nullable=True)
    unified_risk_score = db.Column(db.Float, default=0.0, nullable=True)  # 0.0 - 100.0
    unified_risk_level = db.Column(db.String(30), default="low", nullable=True)  # 'low', 'medium', 'high', 'critical'
    risk_evaluated_at = db.Column(db.DateTime, nullable=True)

    # Human Verification & Audit (Module 5)
    verification_status = db.Column(db.String(30), default="pending", nullable=False)  # 'pending', 'verified', 'rejected'
    verified_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    verified_at = db.Column(db.DateTime, nullable=True)
    rejection_reason = db.Column(db.Text, nullable=True)
    reviewer_notes = db.Column(db.Text, nullable=True)

    # Relationships
    uploader = db.relationship("User", foreign_keys=[uploader_id], backref="uploaded_documents")
    verifier = db.relationship("User", foreign_keys=[verified_by], backref="verified_documents")
    extracted_fields = db.relationship("ExtractedField", backref="document", cascade="all, delete-orphan", lazy="dynamic")
    cases = db.relationship("VerificationCase", backref="document", cascade="all, delete-orphan", lazy="dynamic")

    VALID_DOC_TYPES = ["lab_report", "prescription", "bill", "discharge_summary"]
    VALID_VERIFICATION_STATUSES = ["pending", "verified", "rejected"]

    def to_dict(self):
        return {
            "document_id": self.document_id,
            "patient_id": self.patient_id,
            "uploader_id": self.uploader_id,
            "document_type": self.document_type,
            "original_filename": self.original_filename,
            "stored_filename": self.stored_filename,
            "file_size_bytes": self.file_size_bytes,
            "mime_type": self.mime_type,
            "sha256_hash": self.sha256_hash,
            "upload_status": self.upload_status,
            "processing_status": self.processing_status,
            "ocr_method": self.ocr_method,
            "average_confidence": round(self.average_confidence * 100, 1) if self.average_confidence else 0.0,
            "page_count": self.page_count,
            "tamper_risk_level": self.tamper_risk_level or "low",
            "tamper_risk_score": round(self.tamper_risk_score, 1) if self.tamper_risk_score is not None else 0.0,
            "tamper_scan_timestamp": self.tamper_scan_timestamp.isoformat() if self.tamper_scan_timestamp else None,
            "unified_risk_score": round(self.unified_risk_score, 1) if self.unified_risk_score is not None else 0.0,
            "unified_risk_level": self.unified_risk_level or "low",
            "risk_evaluated_at": self.risk_evaluated_at.isoformat() if self.risk_evaluated_at else None,
            "verification_status": self.verification_status or "pending",
            "verified_by": self.verified_by,
            "verified_at": self.verified_at.isoformat() if self.verified_at else None,
            "rejection_reason": self.rejection_reason,
            "reviewer_notes": self.reviewer_notes,
            "upload_timestamp": self.upload_timestamp.isoformat() if self.upload_timestamp else None,
        }

    def __repr__(self):
        return f"<MedicalDocument #{self.document_id} {self.original_filename} [{self.processing_status}]>"


class ExtractedField(db.Model):
    __tablename__ = "extracted_fields"

    field_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    field_category = db.Column(db.String(50), nullable=False)  # 'patient', 'doctor', 'hospital', 'lab_test', 'date', 'diagnosis', 'report_info'
    field_name = db.Column(db.String(100), nullable=False)  # e.g., 'patient_name', 'fasting_glucose', 'hba1c'
    field_label = db.Column(db.String(150), nullable=False)  # e.g., "Patient Full Name", "Fasting Blood Sugar"
    extracted_value = db.Column(db.Text, nullable=True)  # Raw value directly from OCR
    corrected_value = db.Column(db.Text, nullable=True)  # Manually corrected value
    unit = db.Column(db.String(50), nullable=True)  # e.g., "mg/dL", "g/dL"
    reference_range = db.Column(db.String(100), nullable=True)  # e.g., "70 - 100"
    confidence = db.Column(db.Float, default=0.0)  # OCR Confidence 0.0 - 1.0
    is_corrected = db.Column(db.Boolean, default=False, nullable=False)
    corrected_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    corrected_at = db.Column(db.DateTime, nullable=True)

    # Relationships
    editor = db.relationship("User", foreign_keys=[corrected_by])
    corrections = db.relationship("FieldCorrectionHistory", backref="field", cascade="all, delete-orphan", lazy="dynamic")

    @property
    def display_value(self):
        """Returns corrected value if available, otherwise original extracted value."""
        if self.is_corrected and self.corrected_value is not None:
            return self.corrected_value
        return self.extracted_value or "N/A"

    def to_dict(self):
        return {
            "field_id": self.field_id,
            "document_id": self.document_id,
            "field_category": self.field_category,
            "field_name": self.field_name,
            "field_label": self.field_label,
            "extracted_value": self.extracted_value,
            "corrected_value": self.corrected_value,
            "display_value": self.display_value,
            "unit": self.unit,
            "reference_range": self.reference_range,
            "confidence": round(self.confidence * 100, 1) if self.confidence else 0.0,
            "is_corrected": self.is_corrected,
            "corrected_by": self.corrected_by,
            "corrected_at": self.corrected_at.isoformat() if self.corrected_at else None,
        }

    def __repr__(self):
        return f"<ExtractedField {self.field_name}='{self.display_value}' conf={self.confidence}>"


class FieldCorrectionHistory(db.Model):
    __tablename__ = "field_correction_history"

    history_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    field_id = db.Column(db.Integer, db.ForeignKey("extracted_fields.field_id", ondelete="CASCADE"), nullable=False, index=True)
    old_value = db.Column(db.Text, nullable=True)
    new_value = db.Column(db.Text, nullable=True)
    changed_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="RESTRICT"), nullable=False)
    changed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    reason = db.Column(db.String(255), nullable=True)

    user = db.relationship("User", foreign_keys=[changed_by])

    def to_dict(self):
        return {
            "history_id": self.history_id,
            "field_id": self.field_id,
            "old_value": self.old_value,
            "new_value": self.new_value,
            "changed_by": self.changed_by,
            "changed_at": self.changed_at.isoformat() if self.changed_at else None,
            "reason": self.reason,
        }

    def __repr__(self):
        return f"<FieldCorrectionHistory field_id={self.field_id} '{self.old_value}' -> '{self.new_value}'>"


class DuplicateRecord(db.Model):
    __tablename__ = "duplicate_records"

    dup_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    matched_document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    match_type = db.Column(db.String(50), nullable=False)  # 'exact_sha256', 'perceptual_image_hash', 'text_cosine_similarity'
    similarity_percentage = db.Column(db.Float, nullable=False)  # 0.0 - 100.0
    is_cross_patient_duplicate = db.Column(db.Boolean, default=False, nullable=False)
    evidence_text = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(30), default="flagged", nullable=False)  # 'flagged', 'reviewed', 'dismissed'
    detected_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    document = db.relationship("MedicalDocument", foreign_keys=[document_id], backref="duplicate_matches")
    matched_document = db.relationship("MedicalDocument", foreign_keys=[matched_document_id], backref="matched_by_duplicates")

    __table_args__ = (
        db.UniqueConstraint("document_id", "matched_document_id", "match_type", name="uq_doc_matched_type"),
    )

    def to_dict(self):
        return {
            "dup_id": self.dup_id,
            "document_id": self.document_id,
            "matched_document_id": self.matched_document_id,
            "match_type": self.match_type,
            "similarity_percentage": round(self.similarity_percentage, 1),
            "is_cross_patient_duplicate": self.is_cross_patient_duplicate,
            "evidence_text": self.evidence_text,
            "status": self.status,
            "detected_at": self.detected_at.isoformat() if self.detected_at else None,
        }

    def __repr__(self):
        return f"<DuplicateRecord #{self.dup_id}: Doc #{self.document_id} matched #{self.matched_document_id} [{self.match_type} {self.similarity_percentage}%]>"


class TamperRecord(db.Model):
    __tablename__ = "tamper_records"

    tamper_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    detection_type = db.Column(db.String(60), nullable=False)  # 'pdf_metadata', 'font_inconsistency', 'image_ela', 'date_timeline', 'rule_engine'
    severity = db.Column(db.String(20), default="warning", nullable=False)  # 'info', 'low', 'medium', 'high', 'critical'
    confidence_score = db.Column(db.Float, default=1.0)  # 0.0 - 1.0
    evidence_description = db.Column(db.Text, nullable=False)
    page_number = db.Column(db.Integer, default=1, nullable=True)
    region_coordinates = db.Column(db.Text, nullable=True)  # JSON-encoded bbox {"x0": ..., "y0": ..., "x1": ..., "y1": ..., "page": 1}
    analysis_status = db.Column(db.String(30), default="flagged", nullable=False)  # 'flagged', 'reviewed', 'dismissed'
    detected_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    document = db.relationship("MedicalDocument", foreign_keys=[document_id], backref=db.backref("tamper_records", cascade="all, delete-orphan", lazy="dynamic"))

    def to_dict(self):
        return {
            "tamper_id": self.tamper_id,
            "document_id": self.document_id,
            "detection_type": self.detection_type,
            "severity": self.severity,
            "confidence_score": round(self.confidence_score, 2) if self.confidence_score else 0.0,
            "evidence_description": self.evidence_description,
            "page_number": self.page_number,
            "region_coordinates": self.region_coordinates,
            "analysis_status": self.analysis_status,
            "detected_at": self.detected_at.isoformat() if self.detected_at else None,
        }

    def __repr__(self):
        return f"<TamperRecord #{self.tamper_id}: Doc #{self.document_id} [{self.detection_type} - {self.severity}]>"


class VerificationCase(db.Model):
    __tablename__ = "verification_cases"

    case_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="RESTRICT"), nullable=False, index=True)
    previous_status = db.Column(db.String(30), nullable=False)
    decision = db.Column(db.String(30), nullable=False)  # 'verified', 'rejected'
    notes = db.Column(db.Text, nullable=True)
    rejection_reason = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    reviewer = db.relationship("User", foreign_keys=[reviewer_id])

    VALID_DECISIONS = ["verified", "rejected"]

    def to_dict(self):
        return {
            "case_id": self.case_id,
            "document_id": self.document_id,
            "reviewer_id": self.reviewer_id,
            "reviewer_name": self.reviewer.full_name if self.reviewer else "Unknown",
            "previous_status": self.previous_status,
            "decision": self.decision,
            "notes": self.notes,
            "rejection_reason": self.rejection_reason,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<VerificationCase #{self.case_id}: Doc #{self.document_id} decision='{self.decision}' by User #{self.reviewer_id}>"


class ReportComparisonRecord(db.Model):
    __tablename__ = "report_comparisons"

    comparison_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False, index=True)
    base_doc_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    target_doc_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    performed_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    summary_text = db.Column(db.Text, nullable=True)
    significant_changes_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    patient = db.relationship("Patient", foreign_keys=[patient_id])
    base_doc = db.relationship("MedicalDocument", foreign_keys=[base_doc_id])
    target_doc = db.relationship("MedicalDocument", foreign_keys=[target_doc_id])
    user = db.relationship("User", foreign_keys=[performed_by])

    def to_dict(self):
        return {
            "comparison_id": self.comparison_id,
            "patient_id": self.patient_id,
            "base_doc_id": self.base_doc_id,
            "target_doc_id": self.target_doc_id,
            "performed_by": self.performed_by,
            "summary_text": self.summary_text,
            "significant_changes_count": self.significant_changes_count,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<ReportComparison #{self.comparison_id}: Doc #{self.base_doc_id} vs #{self.target_doc_id}>"


class PrescriptionConsistencyRecord(db.Model):
    __tablename__ = "prescription_consistency_records"

    check_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    prescription_doc_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    clinical_doc_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False, index=True)
    patient_match_status = db.Column(db.String(30), default="matched", nullable=False)  # 'matched', 'mismatched', 'uncertain'
    patient_similarity_pct = db.Column(db.Float, default=100.0)
    timeline_status = db.Column(db.String(30), default="valid", nullable=False)  # 'valid', 'inverted', 'stale'
    days_difference = db.Column(db.Integer, default=0)
    tests_requested_count = db.Column(db.Integer, default=0)
    tests_completed_count = db.Column(db.Integer, default=0)
    tests_matched_count = db.Column(db.Integer, default=0)
    consistency_score = db.Column(db.Float, default=100.0)  # 0.0 - 100.0
    consistency_status = db.Column(db.String(30), default="consistent", nullable=False)  # 'consistent', 'minor_discrepancy', 'flagged'
    findings_json = db.Column(db.Text, nullable=True)
    checked_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    prescription_doc = db.relationship("MedicalDocument", foreign_keys=[prescription_doc_id])
    clinical_doc = db.relationship("MedicalDocument", foreign_keys=[clinical_doc_id])
    patient = db.relationship("Patient", foreign_keys=[patient_id])

    def to_dict(self):
        return {
            "check_id": self.check_id,
            "prescription_doc_id": self.prescription_doc_id,
            "clinical_doc_id": self.clinical_doc_id,
            "patient_id": self.patient_id,
            "patient_match_status": self.patient_match_status,
            "patient_similarity_pct": self.patient_similarity_pct,
            "timeline_status": self.timeline_status,
            "days_difference": self.days_difference,
            "tests_requested_count": self.tests_requested_count,
            "tests_completed_count": self.tests_completed_count,
            "tests_matched_count": self.tests_matched_count,
            "consistency_score": self.consistency_score,
            "consistency_status": self.consistency_status,
            "checked_at": self.checked_at.isoformat() if self.checked_at else None,
        }


class BillingAuditRecord(db.Model):
    __tablename__ = "billing_audit_records"

    audit_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    bill_doc_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    prescription_doc_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True, index=True)
    lab_doc_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=True, index=True)

    total_billed_amount = db.Column(db.Float, default=0.0, nullable=False)
    calculated_sum_amount = db.Column(db.Float, default=0.0, nullable=False)
    math_discrepancy_amount = db.Column(db.Float, default=0.0, nullable=False)
    math_valid = db.Column(db.Boolean, default=True, nullable=False)

    line_items_count = db.Column(db.Integer, default=0, nullable=False)
    duplicate_items_count = db.Column(db.Integer, default=0, nullable=False)
    unprescribed_items_count = db.Column(db.Integer, default=0, nullable=False)
    unperformed_lab_items_count = db.Column(db.Integer, default=0, nullable=False)
    unbundled_items_count = db.Column(db.Integer, default=0, nullable=False)

    discrepancy_score = db.Column(db.Float, default=100.0, nullable=False)  # 0.0 - 100.0
    audit_status = db.Column(db.String(30), default="clean", nullable=False)  # 'clean', 'minor_discrepancy', 'flagged'

    line_items_json = db.Column(db.Text, nullable=True)
    findings_json = db.Column(db.Text, nullable=True)
    audited_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    bill_doc = db.relationship("MedicalDocument", foreign_keys=[bill_doc_id])
    prescription_doc = db.relationship("MedicalDocument", foreign_keys=[prescription_doc_id])
    lab_doc = db.relationship("MedicalDocument", foreign_keys=[lab_doc_id])
    patient = db.relationship("Patient", foreign_keys=[patient_id])

    def to_dict(self):
        return {
            "audit_id": self.audit_id,
            "bill_doc_id": self.bill_doc_id,
            "prescription_doc_id": self.prescription_doc_id,
            "lab_doc_id": self.lab_doc_id,
            "patient_id": self.patient_id,
            "total_billed_amount": self.total_billed_amount,
            "calculated_sum_amount": self.calculated_sum_amount,
            "math_discrepancy_amount": self.math_discrepancy_amount,
            "math_valid": self.math_valid,
            "line_items_count": self.line_items_count,
            "duplicate_items_count": self.duplicate_items_count,
            "unprescribed_items_count": self.unprescribed_items_count,
            "unperformed_lab_items_count": self.unperformed_lab_items_count,
            "unbundled_items_count": self.unbundled_items_count,
            "discrepancy_score": self.discrepancy_score,
            "audit_status": self.audit_status,
            "audited_at": self.audited_at.isoformat() if self.audited_at else None,
        }

    def __repr__(self):
        return f"<BillingAuditRecord #{self.audit_id}: Bill #{self.bill_doc_id} [{self.audit_status} score={self.discrepancy_score}]>"


class DocumentRiskEvaluation(db.Model):
    __tablename__ = "document_risk_evaluations"

    evaluation_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=True, index=True)

    risk_score = db.Column(db.Float, default=0.0, nullable=False)  # 0.0 - 100.0 (Higher = more suspicious)
    risk_level = db.Column(db.String(30), default="low", nullable=False)  # 'low', 'medium', 'high', 'critical'

    # Sub-scores by investigative dimension
    tamper_subscore = db.Column(db.Float, default=0.0, nullable=False)
    duplicate_subscore = db.Column(db.Float, default=0.0, nullable=False)
    timeline_subscore = db.Column(db.Float, default=0.0, nullable=False)
    consistency_subscore = db.Column(db.Float, default=0.0, nullable=False)
    billing_subscore = db.Column(db.Float, default=0.0, nullable=False)
    clinical_data_quality_subscore = db.Column(db.Float, default=0.0, nullable=False)

    indicators_json = db.Column(db.Text, nullable=True)  # Forensic fraud indicators
    clinical_findings_json = db.Column(db.Text, nullable=True)  # Physiological/lab variance (Non-fraud disclaimer)
    recommendations_json = db.Column(db.Text, nullable=True)  # Actionable next steps for investigator

    evaluated_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    document = db.relationship("MedicalDocument", foreign_keys=[document_id])
    patient = db.relationship("Patient", foreign_keys=[patient_id])

    def to_dict(self):
        return {
            "evaluation_id": self.evaluation_id,
            "document_id": self.document_id,
            "patient_id": self.patient_id,
            "risk_score": round(self.risk_score, 1),
            "risk_level": self.risk_level,
            "tamper_subscore": round(self.tamper_subscore, 1),
            "duplicate_subscore": round(self.duplicate_subscore, 1),
            "timeline_subscore": round(self.timeline_subscore, 1),
            "consistency_subscore": round(self.consistency_subscore, 1),
            "billing_subscore": round(self.billing_subscore, 1),
            "clinical_data_quality_subscore": round(self.clinical_data_quality_subscore, 1),
            "evaluated_at": self.evaluated_at.isoformat() if self.evaluated_at else None,
        }

    def __repr__(self):
        return f"<DocumentRiskEvaluation #{self.evaluation_id}: Doc #{self.document_id} [{self.risk_level} {self.risk_score}%]>"


class DocumentVersion(db.Model):
    __tablename__ = "document_versions"

    version_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = db.Column(db.Integer, nullable=False, default=1)
    event_type = db.Column(db.String(50), nullable=False, default="forensic_scan")  # 'initial_upload', 'forensic_scan', 'field_correction', 'verification_update', 'linked_revision'
    sha256_hash = db.Column(db.String(64), nullable=True)
    phash = db.Column(db.String(64), nullable=True)
    tamper_risk_score = db.Column(db.Float, default=0.0)
    tamper_risk_level = db.Column(db.String(30), default="low")
    change_summary = db.Column(db.Text, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    document = db.relationship(
        "MedicalDocument",
        foreign_keys=[document_id],
        backref=db.backref("versions", cascade="all, delete-orphan", lazy="dynamic"),
    )
    actor = db.relationship("User", foreign_keys=[created_by])

    def to_dict(self):
        return {
            "version_id": self.version_id,
            "document_id": self.document_id,
            "version_number": self.version_number,
            "event_type": self.event_type,
            "sha256_hash": self.sha256_hash,
            "phash": self.phash,
            "tamper_risk_score": round(self.tamper_risk_score, 1) if self.tamper_risk_score is not None else 0.0,
            "tamper_risk_level": self.tamper_risk_level or "low",
            "change_summary": self.change_summary,
            "created_by": self.created_by,
            "actor_name": self.actor.full_name if self.actor else "System",
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<DocumentVersion v{self.version_number} Doc #{self.document_id} [{self.event_type}]>"


