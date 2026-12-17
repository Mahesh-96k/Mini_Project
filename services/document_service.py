import os
import hashlib
import uuid
import re
import logging
from datetime import datetime
from pathlib import Path
from werkzeug.utils import secure_filename

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, FieldCorrectionHistory, DuplicateRecord, TamperRecord
from services.ocr_pipeline import extract_document_text, extract_medical_fields
from services.duplicate_detector import compute_document_phash, run_multi_modal_duplicate_scan
from services.tampering_detector import run_tampering_rules_engine

logger = logging.getLogger("meditrust.document")

ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB

# Magic byte signatures for MIME validation
MAGIC_SIGNATURES = {
    ".pdf": b"%PDF-",
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
}


def calculate_sha256(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def validate_upload(file_storage, max_size=MAX_FILE_SIZE_BYTES):
    """
    Validates file extension, magic signature, and size.
    Prevents path traversal and MIME spoofing.
    Returns (is_valid, error_message, file_bytes, safe_filename, extension).
    """
    if not file_storage or not file_storage.filename:
        return False, "No file selected for upload.", None, None, None

    filename = secure_filename(file_storage.filename)
    if not filename:
        return False, "Invalid or unsafe filename.", None, None, None

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return False, f"Unsupported file type '{ext}'. Allowed types: PDF, PNG, JPG, JPEG.", None, None, None

    # Read bytes and check size
    file_bytes = file_storage.read()
    file_storage.seek(0)  # Reset stream

    if len(file_bytes) == 0:
        return False, "The uploaded file is empty (0 bytes).", None, None, None

    if len(file_bytes) > max_size:
        max_mb = max_size // (1024 * 1024)
        return False, f"File size ({round(len(file_bytes) / (1024*1024), 2)} MB) exceeds the maximum allowed limit of {max_mb} MB.", None, None, None

    # Verify magic signature
    expected_magic = MAGIC_SIGNATURES.get(ext)
    if expected_magic:
        if ext in (".jpg", ".jpeg"):
            if not file_bytes.startswith(expected_magic):
                return False, "File content does not match the declared JPEG image type.", None, None, None
        else:
            if not file_bytes.startswith(expected_magic):
                return False, f"File content does not match the declared {ext.upper()} document type.", None, None, None

    # Save and ingest helper end -> compute_sha256, read_document_bytes below
    return True, None, file_bytes, filename, ext


def read_document_bytes(doc: MedicalDocument) -> bytes:
    """Reads stored document bytes and transparently decrypts 'MTENC1:' encrypted files."""
    if not doc or not doc.file_path or not os.path.exists(doc.file_path):
        raise FileNotFoundError("Document file not found on storage.")
    with open(doc.file_path, "rb") as f:
        raw = f.read()
    from services.security_service import decrypt_file_bytes
    return decrypt_file_bytes(raw)


def get_or_create_patient_for_user(user: User, custom_full_name: str = None) -> Patient:
    """
    Retrieves or creates a Patient record for an authenticated user.
    """
    patient = Patient.query.filter_by(user_id=user.user_id).first()
    if not patient:
        global_pid = f"MT-P-{uuid.uuid4().hex[:12].upper()}"
        patient = Patient(
            user_id=user.user_id,
            global_pid=global_pid,
            full_name=custom_full_name or user.full_name or user.username,
        )
        db.session.add(patient)
        db.session.commit()
    return patient


def save_and_ingest_document(uploader: User, file_storage, upload_folder: str, document_type: str = "lab_report", patient_id: int = None, custom_patient_name: str = None) -> MedicalDocument:
    """
    Validates, hashes, stores to disk, and creates a MedicalDocument record in the database.
    """
    is_valid, err, file_bytes, safe_filename, ext = validate_upload(file_storage)
    if not is_valid:
        raise ValueError(err)

    if document_type not in MedicalDocument.VALID_DOC_TYPES and document_type not in ("auto", "radiology_report", "medical_bill"):
        document_type = "lab_report"
    if document_type == "medical_bill":
        document_type = "bill"

    # Determine Patient
    if patient_id:
        patient = Patient.query.get(patient_id)
        if not patient:
            raise ValueError(f"Patient ID #{patient_id} does not exist.")
    else:
        patient = get_or_create_patient_for_user(uploader, custom_full_name=custom_patient_name)

    # Compute SHA-256
    sha256_hash = calculate_sha256(file_bytes)

    # Secure unique storage name
    unique_id = uuid.uuid4().hex
    stored_filename = f"{unique_id}_{safe_filename}"
    file_path = os.path.join(upload_folder, stored_filename)

    # Ensure upload directory exists
    os.makedirs(upload_folder, exist_ok=True)

    # Write file bytes
    with open(file_path, "wb") as f:
        f.write(file_bytes)

    # Determine MIME
    mime_type = "application/pdf" if ext == ".pdf" else f"image/{ext.lstrip('.')}"

    # Compute pHash for perceptual similarity detection
    doc_phash = compute_document_phash(file_path)
    now = datetime.utcnow()

    doc = MedicalDocument(
        patient_id=patient.patient_id,
        uploader_id=uploader.user_id,
        document_type=document_type,
        original_filename=safe_filename,
        stored_filename=stored_filename,
        stored_file_name=stored_filename,
        file_path=file_path,
        file_size_bytes=len(file_bytes),
        mime_type=mime_type,
        sha256_hash=sha256_hash,
        file_sha256=sha256_hash,
        uploaded_by=uploader.user_id,
        phash=doc_phash,
        upload_status="uploaded",
        processing_status="pending",
        created_at=now,
        internal_reference=f"DOC-{now.year}-{uuid.uuid4().hex[:6].upper()}",
    )
    db.session.add(doc)
    db.session.commit()

    # Refine reference with zero-padded document_id
    doc.internal_reference = f"DOC-{now.year}-{doc.document_id:06d}"
    db.session.commit()

    return doc


def process_medical_document(document_id: int) -> MedicalDocument:
    """
    Runs the Hybrid OCR pipeline and extracts medical fields.
    Updates processing status and saves structured ExtractedField entries.
    """
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        raise ValueError(f"Document #{document_id} not found.")

    doc.processing_status = "processing"
    db.session.commit()

    try:
        # Step 1: Run Text & Confidence OCR Extraction
        ocr_res = extract_document_text(doc.file_path)
        raw_text = ocr_res["text"]
        ocr_method = ocr_res["method"]
        avg_conf = ocr_res["average_confidence"]
        page_count = ocr_res.get("page_count", 1)
        word_records = ocr_res.get("word_records", [])

        # Step 2: Run Medical Field Extraction (Layout-Aware)
        extracted_fields = extract_medical_fields(
            raw_text,
            ocr_method=ocr_method,
            word_records=word_records,
            file_path=doc.file_path,
        )

        # Clear prior extracted fields if re-processing
        ExtractedField.query.filter_by(document_id=doc.document_id).delete()

        # Step 3: Populate ExtractedField records in DB
        for item in extracted_fields:
            field = ExtractedField(
                document_id=doc.document_id,
                field_category=item["field_category"],
                field_name=item["field_name"],
                field_label=item["field_label"],
                extracted_value=item["extracted_value"],
                unit=item["unit"],
                reference_range=item["reference_range"],
                confidence=item["confidence"],
                is_corrected=False,
            )
            db.session.add(field)

        # Also persist full dynamic test battery (ALL Detected Tests)
        all_tests = getattr(extracted_fields, "all_tests", [])
        for t in all_tests:
            flag_str = f" {t['flag']}" if t.get("flag") else ""
            t_field = ExtractedField(
                document_id=doc.document_id,
                field_category="all_tests",
                field_name=f"test_p{t.get('page', 1)}_{re.sub(r'[^a-zA-Z0-9_]', '_', t['test_name']).lower()[:40]}",
                field_label=t["test_name"],
                extracted_value=f"{t['value']}{flag_str}".strip(),
                unit=t.get("unit") or None,
                reference_range=t.get("reference_range") or None,
                confidence=t.get("confidence", 0.90),
                is_corrected=False,
            )
            db.session.add(t_field)

        # Update Document state with honest computed confidence
        computed_conf = getattr(extracted_fields, "overall_confidence", avg_conf)
        doc.processing_status = "extracted"
        doc.ocr_method = ocr_method
        doc.average_confidence = computed_conf
        doc.extracted_text_raw = raw_text
        doc.page_count = page_count
        doc.processing_error = None
        db.session.commit()

        # Step 3B: Automatic Medical Report Classification (Module 2 / 19)
        try:
            from services.document_classifier_service import document_classifier_service
            clf_info = document_classifier_service.classify_text(raw_text or doc.original_filename or "")
            predicted_type = clf_info.get("predicted_type", "lab_report")
            if doc.document_type == "auto":
                mapped_type = "bill" if predicted_type == "medical_bill" else predicted_type
                doc.document_type = mapped_type if mapped_type in ("lab_report", "prescription", "bill", "discharge_summary", "radiology_report") else "lab_report"
                db.session.commit()
            try:
                document_classifier_service.classify_and_tag_document(doc.document_id)
            except Exception as clf_db_err:
                logger.debug(f"Classifier DB tag skipped for Doc #{doc.document_id}: {clf_db_err}")
        except Exception as clf_err:
            logger.warning(f"Document classification warning for Doc #{doc.document_id}: {clf_err}")

        # Step 3C: Medical Terminology Recognition (LOINC / ICD-10 / RxNorm)
        try:
            from services.terminology_service import tag_document_concepts
            tag_document_concepts(doc.document_id)
        except Exception as term_err:
            logger.debug(f"Terminology tagging skipped for Doc #{doc.document_id}: {term_err}")

        # Step 3D: Multilingual Script Detection & Extraction
        try:
            from services.multilingual_ocr_service import multilingual_ocr_service
            multilingual_ocr_service.process_document_multilingual(doc.document_id)
        except Exception as ml_err:
            logger.debug(f"Multilingual processing skipped for Doc #{doc.document_id}: {ml_err}")

        # Step 3E: Encrypt sensitive medical record payload into encrypted vault (Module 14)
        try:
            from services.security_service import encrypt_document_vault
            encrypt_document_vault(doc.document_id, encrypt_file_on_disk=False)
        except Exception as enc_err:
            logger.debug(f"Encrypted vault snapshot skipped for Doc #{doc.document_id}: {enc_err}")

        # Step 4: Multi-Modal Duplicate Detection Scan
        try:
            run_multi_modal_duplicate_scan(doc.document_id)
        except Exception as scan_err:
            logger.warning(f"Duplicate scan warning for Doc #{doc.document_id}: {scan_err}")

        # Step 5: Tampering & Fraud Indicator Rules Engine
        try:
            run_tampering_rules_engine(doc.document_id)
        except Exception as tamper_err:
            logger.warning(f"Tampering scan warning for Doc #{doc.document_id}: {tamper_err}")

        # Audit log
        audit = AuditTrailLog(
            user_id=doc.uploader_id,
            action_type="DOCUMENT_PROCESSED",
            details=f"Document #{doc.document_id} processed via {ocr_method} (Avg Confidence: {round(avg_conf*100,1)}%).",
        )
        db.session.add(audit)
        db.session.commit()

        # Step 6: Dispatch Notifications (Module 5)
        try:
            from models.notification import Notification
            # Processing complete notification to uploader
            notif_proc = Notification(
                user_id=doc.uploader_id,
                title="Document Processing Complete",
                message=f"Document '{doc.original_filename}' (Doc #{doc.document_id}) has been processed successfully ({ocr_method}).",
                category="processing_complete",
                link_url=f"/documents/{doc.document_id}",
                created_at=datetime.utcnow(),
            )
            db.session.add(notif_proc)

            # Check if duplicates found
            dup_count = DuplicateRecord.query.filter_by(document_id=doc.document_id).count()
            if dup_count > 0:
                notif_dup = Notification(
                    user_id=doc.uploader_id,
                    title="Potential Duplicate Detected",
                    message=f"Document '{doc.original_filename}' matched {dup_count} existing document(s) in the system.",
                    category="duplicate_found",
                    link_url=f"/documents/{doc.document_id}/duplicates",
                    created_at=datetime.utcnow(),
                )
                db.session.add(notif_dup)

            # Check if tampering flagged
            tamper_count = TamperRecord.query.filter_by(document_id=doc.document_id).count()
            if tamper_count > 0 or doc.tamper_risk_level in ["high", "critical"]:
                reviewers = User.query.filter(User.role.in_(["reviewer", "admin"]), User.is_active == True).all()
                for rev in reviewers:
                    notif_tamp = Notification(
                        user_id=rev.user_id,
                        title="Tampering / High Risk Flagged",
                        message=f"Doc #{doc.document_id} ('{doc.original_filename}') triggered {tamper_count} fraud/tamper indicator(s) with risk '{doc.tamper_risk_level}'.",
                        category="tampering_flagged",
                        link_url=f"/cases/{doc.document_id}",
                        created_at=datetime.utcnow(),
                    )
                    db.session.add(notif_tamp)

            # Verification pending notification to reviewers
            reviewers = User.query.filter(User.role.in_(["reviewer", "admin"]), User.is_active == True).all()
            for rev in reviewers:
                notif_pending = Notification(
                    user_id=rev.user_id,
                    title="New Document Pending Verification",
                    message=f"Doc #{doc.document_id} ('{doc.original_filename}') is queued for human review.",
                    category="pending_verification",
                    link_url=f"/cases/{doc.document_id}",
                    created_at=datetime.utcnow(),
                )
                db.session.add(notif_pending)

            db.session.commit()

            # Step 6B: Critical Laboratory Result Notifications (Module 6)
            try:
                from services.test_analysis_service import analyze_document_blood_tests
                analyze_document_blood_tests(doc.document_id, notify_critical=True)
            except Exception as lab_alert_err:
                logger.debug(f"Critical lab check skipped for Doc #{doc.document_id}: {lab_alert_err}")
        except Exception as notif_err:
            logger.warning(f"Notification dispatch warning for Doc #{doc.document_id}: {notif_err}")

        return doc

    except Exception as e:
        logger.exception(f"Processing error on document #{document_id}: {e}")
        doc.processing_status = "failed"
        doc.processing_error = str(e)
        db.session.commit()
        raise


def correct_extracted_field(field_id: int, new_value: str, editor: User, reason: str = "Manual User Correction") -> ExtractedField:
    """
    Records correction history and updates the active display value of an extracted field.
    """
    field = ExtractedField.query.get(field_id)
    if not field:
        raise ValueError(f"Extracted field #{field_id} not found.")

    old_val = field.display_value
    cleaned_new_val = str(new_value).strip() if new_value is not None else ""

    # Record history
    history = FieldCorrectionHistory(
        field_id=field.field_id,
        old_value=old_val,
        new_value=cleaned_new_val,
        changed_by=editor.user_id,
        reason=reason,
    )
    db.session.add(history)

    # Update field
    field.corrected_value = cleaned_new_val
    field.is_corrected = True
    field.corrected_by = editor.user_id
    field.corrected_at = datetime.utcnow()
    db.session.commit()

    # Log audit trail
    audit = AuditTrailLog(
        user_id=editor.user_id,
        action_type="FIELD_CORRECTION",
        details=f"Field '{field.field_name}' on Doc #{field.document_id} corrected from '{old_val}' to '{cleaned_new_val}'.",
    )
    db.session.add(audit)
    db.session.commit()

    return field
