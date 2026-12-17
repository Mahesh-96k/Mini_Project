import base64
import hashlib
import json
import os
from datetime import datetime
from cryptography.fernet import Fernet, InvalidToken
from flask import current_app, has_app_context

from core.extensions import db

TEXT_PREFIX = "enc:v1:"
FILE_HEADER = b"MTENC1:"
SCHEME_NAME = "Fernet-AES128-HMAC-SHA256"


def _derive_fernet_key() -> bytes:
    """Derives a deterministic 32-byte URL-safe base64 Fernet key from app secret configuration."""
    env_key = os.getenv("MEDITRUST_ENCRYPTION_KEY", "").strip()
    if env_key:
        try:
            Fernet(env_key.encode("utf-8"))
            return env_key.encode("utf-8")
        except Exception:
            digest = hashlib.sha256(env_key.encode("utf-8")).digest()
            return base64.urlsafe_b64encode(digest)

    secret = None
    if has_app_context():
        secret = current_app.config.get("SECRET_KEY")
    if not secret:
        secret = (
            os.getenv("FLASK_SECRET_KEY")
            or os.getenv("SECRET_KEY")
            or "meditrust-production-audit-sec-key-32b"
        )
    digest = hashlib.sha256(str(secret).encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def get_fernet_cipher() -> Fernet:
    return Fernet(_derive_fernet_key())


def encrypt_sensitive_text(plaintext: str) -> str:
    """Encrypts a UTF-8 sensitive string using Fernet authenticated encryption."""
    if plaintext is None:
        return None
    text = str(plaintext)
    if text.startswith(TEXT_PREFIX):
        return text
    token = get_fernet_cipher().encrypt(text.encode("utf-8")).decode("utf-8")
    return f"{TEXT_PREFIX}{token}"


def decrypt_sensitive_text(value: str) -> str:
    """Decrypts an encrypted 'enc:v1:...' string; passes legacy plaintext through."""
    if value is None:
        return None
    text = str(value)
    if not text.startswith(TEXT_PREFIX):
        return text
    raw_token = text[len(TEXT_PREFIX):].encode("utf-8")
    try:
        return get_fernet_cipher().decrypt(raw_token).decode("utf-8")
    except InvalidToken:
        raise ValueError("Unable to decrypt medical data: integrity check or key mismatch.")


def is_encrypted_bytes(data: bytes) -> bool:
    return isinstance(data, (bytes, bytearray)) and bytes(data).startswith(FILE_HEADER)


def encrypt_file_bytes(raw_bytes: bytes) -> bytes:
    """Encrypts document binary contents at rest with an explicit integrity-checked header."""
    if raw_bytes is None:
        return b""
    if is_encrypted_bytes(raw_bytes):
        return bytes(raw_bytes)
    encrypted_token = get_fernet_cipher().encrypt(bytes(raw_bytes))
    return FILE_HEADER + encrypted_token


def decrypt_file_bytes(stored_bytes: bytes) -> bytes:
    """Transparently decrypts 'MTENC1:' document bytes; passes legacy unencrypted files through."""
    if not stored_bytes:
        return b""
    if not is_encrypted_bytes(stored_bytes):
        return stored_bytes
    token = bytes(stored_bytes)[len(FILE_HEADER):]
    return get_fernet_cipher().decrypt(token)


def encrypt_document_vault(document_id: int, encrypt_file_on_disk: bool = False) -> dict:
    """
    Encrypts sensitive PHI & document text into EncryptedMedicalRecord using Fernet,
    and optionally encrypts the physical file stored on disk at rest.
    """
    from models.document import MedicalDocument, ExtractedField
    from models.user import EncryptedMedicalRecord, AuditTrailLog

    EncryptedMedicalRecord.__table__.create(db.engine, checkfirst=True)
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        return {"success": False, "error": f"Document #{document_id} not found."}

    patient = doc.patient
    fields = ExtractedField.query.filter_by(document_id=document_id).all()
    sensitive_payload = {
        "document_id": doc.document_id,
        "patient_id": doc.patient_id,
        "patient_global_pid": patient.global_pid if patient else None,
        "patient_name": patient.full_name if patient else None,
        "patient_phone": patient.phone if patient else None,
        "patient_dob": patient.date_of_birth.isoformat() if (patient and patient.date_of_birth) else None,
        "allergies": patient.allergies if patient else None,
        "chronic_conditions": patient.chronic_conditions if patient else None,
        "emergency_contact": patient.emergency_contact if patient else None,
        "extracted_text_raw": doc.extracted_text_raw or "",
        "extracted_fields": [
            {
                "field_name": f.field_name,
                "field_label": f.field_label,
                "value": f.display_value,
            }
            for f in fields
        ],
    }

    canonical_json = json.dumps(sensitive_payload, sort_keys=True)
    sha256_integrity = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
    encrypted_blob = encrypt_sensitive_text(canonical_json)

    file_encrypted_now = False
    if encrypt_file_on_disk and doc.file_path and os.path.exists(doc.file_path):
        with open(doc.file_path, "rb") as f:
            raw = f.read()
        if not is_encrypted_bytes(raw):
            enc_raw = encrypt_file_bytes(raw)
            with open(doc.file_path, "wb") as f:
                f.write(enc_raw)
        file_encrypted_now = True

    rec = EncryptedMedicalRecord.query.filter_by(document_id=document_id).first()
    if not rec:
        rec = EncryptedMedicalRecord(
            document_id=doc.document_id,
            patient_id=doc.patient_id,
            encrypted_payload=encrypted_blob,
            payload_sha256=sha256_integrity,
            encryption_scheme=SCHEME_NAME,
            file_encrypted_at_rest=file_encrypted_now,
            updated_at=datetime.utcnow(),
        )
        db.session.add(rec)
    else:
        rec.encrypted_payload = encrypted_blob
        rec.payload_sha256 = sha256_integrity
        rec.encryption_scheme = SCHEME_NAME
        rec.file_encrypted_at_rest = rec.file_encrypted_at_rest or file_encrypted_now
        rec.updated_at = datetime.utcnow()

    db.session.add(AuditTrailLog(
        user_id=doc.uploader_id,
        action_type="PHI_DATA_ENCRYPTED",
        details=f"Encrypted sensitive medical vault for Document #{doc.document_id} ({SCHEME_NAME}, file_at_rest={rec.file_encrypted_at_rest}).",
        ip_address="127.0.0.1",
    ))
    db.session.commit()

    return {
        "success": True,
        "document_id": doc.document_id,
        "encryption_scheme": SCHEME_NAME,
        "file_encrypted_at_rest": rec.file_encrypted_at_rest,
        "payload_sha256": sha256_integrity,
    }


def decrypt_document_vault(document_id: int) -> dict:
    """Decrypts and verifies the SHA-256 integrity of a stored EncryptedMedicalRecord."""
    from models.user import EncryptedMedicalRecord

    EncryptedMedicalRecord.__table__.create(db.engine, checkfirst=True)
    rec = EncryptedMedicalRecord.query.filter_by(document_id=document_id).first()
    if not rec:
        return {"success": False, "error": f"No encrypted vault record found for Document #{document_id}."}

    plain_json = decrypt_sensitive_text(rec.encrypted_payload)
    computed_hash = hashlib.sha256(plain_json.encode("utf-8")).hexdigest()
    integrity_verified = computed_hash == rec.payload_sha256
    return {
        "success": True,
        "document_id": document_id,
        "encryption_scheme": rec.encryption_scheme,
        "file_encrypted_at_rest": rec.file_encrypted_at_rest,
        "integrity_verified": integrity_verified,
        "payload": json.loads(plain_json),
    }
