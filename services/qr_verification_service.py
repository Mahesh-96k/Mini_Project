"""
QR Code Verification & Digital Signature Service for MediTrust
Handles:
- Cryptographic HMAC-SHA256 digital document sealing
- Tamper-evident QR code issuance and generation
- Computer vision QR code extraction from PDFs & medical images
- Multi-vector authenticity cross-validation (hash, patient PID, signature, revocation)
"""

import os
import json
import hmac
import hashlib
import secrets
from datetime import datetime, timedelta
import cv2
import numpy as np
import pymupdf

from flask import current_app
from core.extensions import db
from models.user import AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument
from models.qr_verification import DocumentDigitalCertificate, QRScanVerificationLog


def get_crypto_secret() -> str:
    """Retrieves secret key for cryptographic digital signatures."""
    try:
        secret = current_app.config.get("SECRET_KEY")
        if secret:
            return secret
    except Exception:
        pass
    return os.getenv("FLASK_SECRET_KEY", "meditrust-digital-signature-salt-2026")


def compute_payload_signature(payload_dict: dict, secret_key: str = None) -> str:
    """Computes HMAC-SHA256 cryptographic signature over canonical JSON."""
    if secret_key is None:
        secret_key = get_crypto_secret()
    # Sort keys for deterministic canonicalization
    canonical_str = json.dumps(payload_dict, sort_keys=True, separators=(",", ":"))
    return hmac.new(secret_key.encode("utf-8"), canonical_str.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_digital_certificate(document_id: int, issuer_name: str = "MediTrust National Health Verifier", validity_days: int = 365) -> dict:
    """
    Issues a tamper-evident digital certificate and cryptographically signed QR payload for a document.
    """
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        return {"error": "Document not found"}

    patient = Patient.query.get(doc.patient_id)
    patient_pid = patient.global_pid if patient and patient.global_pid else f"PAT-{doc.patient_id}"

    # Check if certificate already exists
    cert = DocumentDigitalCertificate.query.filter_by(document_id=document_id).first()

    now = datetime.utcnow()
    expires_at = now + timedelta(days=validity_days)
    verification_token = secrets.token_hex(20)

    payload_data = {
        "ver": "1.0",
        "token": verification_token,
        "doc_id": doc.document_id,
        "sha256": doc.sha256_hash,
        "patient_pid": patient_pid,
        "issuer": issuer_name,
        "issued_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "expires_at": expires_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
    }

    sig = compute_payload_signature(payload_data)
    payload_data["sig"] = sig

    payload_json = json.dumps(payload_data, sort_keys=True)

    if cert:
        # Re-issue / refresh existing certificate
        cert.verification_token = verification_token
        cert.digital_signature = sig
        cert.issuer_name = issuer_name
        cert.issued_at = now
        cert.expires_at = expires_at
        cert.is_revoked = False
        cert.revocation_reason = None
        cert.qr_payload_json = payload_json
    else:
        cert = DocumentDigitalCertificate(
            document_id=document_id,
            verification_token=verification_token,
            signature_algorithm="HMAC-SHA256",
            digital_signature=sig,
            issuer_name=issuer_name,
            issued_at=now,
            expires_at=expires_at,
            is_revoked=False,
            qr_payload_json=payload_json,
        )
        db.session.add(cert)

    # Log in Audit Trail
    audit_log = AuditTrailLog(
        user_id=doc.uploader_id,
        action_type="ISSUE_DIGITAL_CERTIFICATE",
        details=f"Digital verification certificate issued for Document #{document_id} (Token: {verification_token[:8]}...)",
        ip_address="127.0.0.1",
        timestamp=now,
    )
    db.session.add(audit_log)
    db.session.commit()

    return {
        "success": True,
        "certificate_id": cert.certificate_id,
        "verification_token": verification_token,
        "signature": sig,
        "payload": payload_data,
        "qr_payload_json": payload_json,
        "issued_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
    }


def extract_qr_code_from_file(file_path: str) -> str:
    """
    Extracts embedded QR code content from PDF pages or raster images using OpenCV QRCodeDetector.
    """
    if not file_path or not os.path.exists(file_path):
        return None

    detector = cv2.QRCodeDetector()
    ext = os.path.splitext(file_path)[1].lower()

    # 1. Raster Image File (.png, .jpg, .jpeg)
    if ext in [".png", ".jpg", ".jpeg"]:
        img = cv2.imread(file_path)
        if img is not None:
            decoded_text, _, _ = detector.detectAndDecode(img)
            if decoded_text:
                return decoded_text.strip()
        return None

    # 2. PDF Document
    if ext == ".pdf":
        try:
            pdf_doc = pymupdf.open(file_path)
            for page_idx in range(len(pdf_doc)):
                page = pdf_doc[page_idx]
                # Render page to pixmap
                pix = page.get_pixmap(dpi=150)
                # Convert pixmap to numpy array for OpenCV
                img_data = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                if pix.n == 4:  # RGBA to BGR
                    img_bgr = cv2.cvtColor(img_data, cv2.COLOR_RGBA2BGR)
                else:  # RGB to BGR
                    img_bgr = cv2.cvtColor(img_data, cv2.COLOR_RGB2BGR)

                decoded_text, _, _ = detector.detectAndDecode(img_bgr)
                if decoded_text:
                    pdf_doc.close()
                    return decoded_text.strip()
            pdf_doc.close()
        except Exception:
            pass

    return None


def verify_document_qr(document_id: int, qr_payload_raw: str = None, scanned_by_user_id: int = None) -> dict:
    """
    Validates QR code authenticity for a document.
    Cross-checks digital signature, document SHA-256 integrity, patient PID, and revocation state.
    """
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        return {"error": "Document not found", "is_valid": False, "status": "NOT_FOUND"}

    patient = Patient.query.get(doc.patient_id)
    patient_pid = patient.global_pid if patient and patient.global_pid else f"PAT-{doc.patient_id}"

    # Extract QR from file if raw string not explicitly supplied
    if not qr_payload_raw:
        qr_payload_raw = extract_qr_code_from_file(doc.file_path)

    # If document has an issued certificate in DB and no QR on file, we check the issued certificate directly
    cert = DocumentDigitalCertificate.query.filter_by(document_id=document_id).first()

    if not qr_payload_raw and not cert:
        log = QRScanVerificationLog(
            document_id=document_id,
            scanned_by=scanned_by_user_id,
            verification_status="NO_QR_DETECTED",
            is_valid=False,
            qr_payload_raw=None,
            discrepancies_found="No QR code or digital certificate detected on document.",
            scanned_at=datetime.utcnow(),
        )
        db.session.add(log)
        db.session.commit()
        return {
            "is_valid": False,
            "verification_status": "NO_QR_DETECTED",
            "message": "No QR verification code or digital signature was found on this document.",
            "discrepancies": ["Missing digital seal"],
        }

    # If qr_payload_raw is empty but cert exists, use cert payload
    if not qr_payload_raw and cert:
        qr_payload_raw = cert.qr_payload_json

    # Parse Payload
    discrepancies = []
    try:
        data = json.loads(qr_payload_raw) if isinstance(qr_payload_raw, str) else qr_payload_raw
    except Exception:
        log = QRScanVerificationLog(
            document_id=document_id,
            scanned_by=scanned_by_user_id,
            verification_status="INVALID_SIGNATURE",
            is_valid=False,
            qr_payload_raw=str(qr_payload_raw)[:500],
            discrepancies_found="Malformed QR payload: not a valid JSON digital seal.",
            scanned_at=datetime.utcnow(),
        )
        db.session.add(log)
        db.session.commit()
        return {
            "is_valid": False,
            "verification_status": "INVALID_SIGNATURE",
            "message": "Malformed QR payload: cannot parse cryptographic digital seal.",
            "discrepancies": ["Malformed payload structure"],
        }

    claimed_sig = data.get("sig")
    token = data.get("token")

    # 1. Cryptographic Signature Validation
    # Recreate un-signed payload copy
    payload_to_verify = {k: v for k, v in data.items() if k != "sig"}
    expected_sig = compute_payload_signature(payload_to_verify)

    if not claimed_sig or not hmac.compare_digest(claimed_sig, expected_sig):
        discrepancies.append("Digital cryptographic signature does not match payload (Forgery Alert).")
        status = "INVALID_SIGNATURE"
    else:
        # Signature is cryptographically valid. Now inspect certificate and integrity
        db_cert = None
        if token:
            db_cert = DocumentDigitalCertificate.query.filter_by(verification_token=token).first()
        if not db_cert:
            db_cert = cert

        if db_cert and db_cert.is_revoked:
            discrepancies.append(f"Certificate has been REVOKED: {db_cert.revocation_reason or 'No reason provided'}")
            status = "REVOKED"
        elif db_cert and db_cert.expires_at and db_cert.expires_at < datetime.utcnow():
            discrepancies.append("Certificate has EXPIRED.")
            status = "EXPIRED"
        else:
            # Check Document SHA-256 Digest Match
            claimed_hash = data.get("sha256")
            if claimed_hash != doc.sha256_hash:
                discrepancies.append(
                    f"Cryptographic hash mismatch: Digital seal contains {claimed_hash[:16]}..., but current document hash is {doc.sha256_hash[:16]}... (Document Modified Post-Signing)."
                )
                status = "TAMPERED_CONTENT"
            # Check Patient PID Match
            elif data.get("patient_pid") and data.get("patient_pid") != patient_pid:
                discrepancies.append(
                    f"Patient identity mismatch: Digital seal registered for {data.get('patient_pid')}, but document belongs to {patient_pid}."
                )
                status = "IDENTITY_MISMATCH"
            else:
                status = "AUTHENTIC"

    is_valid = (status == "AUTHENTIC")

    # Log Scan
    log = QRScanVerificationLog(
        document_id=document_id,
        scanned_by=scanned_by_user_id,
        verification_status=status,
        is_valid=is_valid,
        qr_payload_raw=str(qr_payload_raw)[:500],
        discrepancies_found="; ".join(discrepancies) if discrepancies else None,
        scanned_at=datetime.utcnow(),
    )
    db.session.add(log)
    db.session.commit()

    return {
        "is_valid": is_valid,
        "verification_status": status,
        "document_id": document_id,
        "patient_pid": patient_pid,
        "issuer": data.get("issuer", "Unknown"),
        "issued_at": data.get("issued_at"),
        "discrepancies": discrepancies,
        "token": token,
    }


def revoke_digital_certificate(document_id: int, reason: str, revoked_by_user_id: int = None) -> dict:
    """Revokes an issued digital certificate for a document."""
    cert = DocumentDigitalCertificate.query.filter_by(document_id=document_id).first()
    if not cert:
        return {"error": "Digital certificate not found for this document"}

    cert.is_revoked = True
    cert.revocation_reason = reason

    audit = AuditTrailLog(
        user_id=revoked_by_user_id,
        action_type="REVOKE_DIGITAL_CERTIFICATE",
        details=f"Digital certificate for Document #{document_id} was REVOKED: {reason}",
        ip_address="127.0.0.1",
        timestamp=datetime.utcnow(),
    )
    db.session.add(audit)
    db.session.commit()

    return {"success": True, "message": "Certificate successfully revoked", "document_id": document_id}
