"""
QR Code Verification & Digital Signature Models
Supports cryptographic document sealing, tamper-evident QR verification,
and digital provenance audit logging.
"""

from datetime import datetime
from core.extensions import db


class DocumentDigitalCertificate(db.Model):
    __tablename__ = "document_digital_certificates"

    certificate_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), unique=True, nullable=False)
    verification_token = db.Column(db.String(64), unique=True, index=True, nullable=False)
    signature_algorithm = db.Column(db.String(50), default="HMAC-SHA256", nullable=False)
    digital_signature = db.Column(db.String(128), nullable=False)
    issuer_name = db.Column(db.String(150), default="MediTrust National Health Verifier", nullable=False)
    issued_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=True)
    is_revoked = db.Column(db.Boolean, default=False, nullable=False)
    revocation_reason = db.Column(db.String(255), nullable=True)
    qr_payload_json = db.Column(db.Text, nullable=False)
    qr_image_relative_path = db.Column(db.String(255), nullable=True)

    # Relationships
    document = db.relationship("MedicalDocument", backref=db.backref("digital_certificate", uselist=False, cascade="all, delete-orphan"))

    def to_dict(self):
        return {
            "certificate_id": self.certificate_id,
            "document_id": self.document_id,
            "verification_token": self.verification_token,
            "signature_algorithm": self.signature_algorithm,
            "digital_signature": self.digital_signature,
            "issuer_name": self.issuer_name,
            "issued_at": self.issued_at.isoformat() if self.issued_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "is_revoked": self.is_revoked,
            "revocation_reason": self.revocation_reason,
            "qr_image_relative_path": self.qr_image_relative_path,
        }


class QRScanVerificationLog(db.Model):
    __tablename__ = "qr_scan_verification_logs"

    scan_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="SET NULL"), nullable=True)
    scanned_by = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    verification_status = db.Column(db.String(50), nullable=False)  # 'AUTHENTIC', 'TAMPERED_CONTENT', 'IDENTITY_MISMATCH', 'INVALID_SIGNATURE', 'NO_QR_DETECTED', 'REVOKED'
    is_valid = db.Column(db.Boolean, default=False, nullable=False)
    qr_payload_raw = db.Column(db.Text, nullable=True)
    discrepancies_found = db.Column(db.Text, nullable=True)
    scanned_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    document = db.relationship("MedicalDocument", backref="qr_scan_logs")
    scanner = db.relationship("User", backref="scanned_qr_logs")

    def to_dict(self):
        return {
            "scan_id": self.scan_id,
            "document_id": self.document_id,
            "scanned_by": self.scanned_by,
            "verification_status": self.verification_status,
            "is_valid": self.is_valid,
            "discrepancies_found": self.discrepancies_found,
            "scanned_at": self.scanned_at.isoformat() if self.scanned_at else None,
        }
