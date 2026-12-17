from datetime import datetime
from core.extensions import db


class InsuranceClaim(db.Model):
    __tablename__ = "insurance_claims"

    claim_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    claim_number = db.Column(db.String(60), unique=True, nullable=False, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False, index=True)
    policy_number = db.Column(db.String(60), nullable=False)
    insurer_name = db.Column(db.String(120), nullable=False, default="MediTrust National Health")
    claimed_amount = db.Column(db.Float, nullable=False)
    approved_amount = db.Column(db.Float, nullable=True)
    bill_document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True)
    discharge_document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True)
    prescription_document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True)
    lab_document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True)
    adjudication_status = db.Column(db.String(30), default="submitted", nullable=False)  # 'submitted', 'in_review', 'approved', 'flagged_audit', 'rejected'
    fraud_risk_score = db.Column(db.Float, default=0.0, nullable=False)
    adjudication_notes = db.Column(db.Text, nullable=True)
    findings_json = db.Column(db.Text, nullable=True)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    adjudicated_at = db.Column(db.DateTime, nullable=True)
    adjudicated_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)

    # Relationships
    patient = db.relationship("Patient", backref=db.backref("claims", cascade="all, delete-orphan", lazy="dynamic"))
    bill_document = db.relationship("MedicalDocument", foreign_keys=[bill_document_id])
    discharge_document = db.relationship("MedicalDocument", foreign_keys=[discharge_document_id])
    prescription_document = db.relationship("MedicalDocument", foreign_keys=[prescription_document_id])
    lab_document = db.relationship("MedicalDocument", foreign_keys=[lab_document_id])
    adjudicator = db.relationship("User", foreign_keys=[adjudicated_by])

    def to_dict(self):
        return {
            "claim_id": self.claim_id,
            "claim_number": self.claim_number,
            "patient_id": self.patient_id,
            "policy_number": self.policy_number,
            "insurer_name": self.insurer_name,
            "claimed_amount": self.claimed_amount,
            "approved_amount": self.approved_amount,
            "bill_document_id": self.bill_document_id,
            "discharge_document_id": self.discharge_document_id,
            "prescription_document_id": self.prescription_document_id,
            "lab_document_id": self.lab_document_id,
            "adjudication_status": self.adjudication_status,
            "fraud_risk_score": round(self.fraud_risk_score, 1),
            "adjudication_notes": self.adjudication_notes,
            "submitted_at": self.submitted_at.isoformat() if self.submitted_at else None,
            "adjudicated_at": self.adjudicated_at.isoformat() if self.adjudicated_at else None,
            "adjudicated_by": self.adjudicated_by,
        }

    def __repr__(self):
        return f"<InsuranceClaim #{self.claim_id} [{self.claim_number}] - {self.adjudication_status}>"
