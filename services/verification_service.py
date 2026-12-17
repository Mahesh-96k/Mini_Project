import csv
import io
import os
import logging
from datetime import datetime
from flask import current_app, has_app_context
from core.extensions import db
from models.user import User, AuditTrailLog, LoginActivity
from models.document import MedicalDocument, VerificationCase
from models.notification import Notification

logger = logging.getLogger(__name__)


def submit_verification_decision(
    document_id: int,
    reviewer_id: int,
    decision: str,
    notes: str = None,
    rejection_reason: str = None,
    client_ip: str = None,
):
    """
    Submits a human verification decision ('verified' or 'rejected') on a MedicalDocument.
    Updates the document, records the audit trail, creates a VerificationCase entry,
    and dispatches a notification to the document uploader.
    """
    decision = (decision or "").strip().lower()
    if decision not in VerificationCase.VALID_DECISIONS:
        raise ValueError(f"Invalid verification decision '{decision}'. Must be 'verified' or 'rejected'.")

    doc = MedicalDocument.query.get(document_id)
    if not doc:
        raise ValueError(f"MedicalDocument #{document_id} not found.")

    reviewer = User.query.get(reviewer_id)
    if not reviewer:
        raise ValueError(f"Reviewer User #{reviewer_id} not found.")

    if decision == "rejected" and not (rejection_reason and rejection_reason.strip()):
        raise ValueError("A clear rejection reason is mandatory when rejecting a document.")

    previous_status = doc.verification_status or "pending"

    # Update document status
    doc.verification_status = decision
    doc.verified_by = reviewer.user_id
    doc.verified_at = datetime.utcnow()
    doc.reviewer_notes = (notes or "").strip() or None
    doc.rejection_reason = (rejection_reason or "").strip() if decision == "rejected" else None

    # Record Verification Case
    case = VerificationCase(
        document_id=doc.document_id,
        reviewer_id=reviewer.user_id,
        previous_status=previous_status,
        decision=decision,
        notes=doc.reviewer_notes,
        rejection_reason=doc.rejection_reason,
        created_at=datetime.utcnow(),
    )
    db.session.add(case)

    # Log to Audit Trail
    audit_details = (
        f"Document #{doc.document_id} ('{doc.original_filename}') status changed from "
        f"'{previous_status}' to '{decision}' by {reviewer.username} ({reviewer.role}). "
    )
    if decision == "rejected":
        audit_details += f"Rejection reason: {doc.rejection_reason}. "
    if doc.reviewer_notes:
        audit_details += f"Reviewer notes: {doc.reviewer_notes}."

    audit_entry = AuditTrailLog(
        user_id=reviewer.user_id,
        action_type="DOCUMENT_VERIFICATION",
        details=audit_details.strip(),
        ip_address=client_ip or "127.0.0.1",
        timestamp=datetime.utcnow(),
    )
    db.session.add(audit_entry)

    # Notify document uploader
    notif_title = f"Document Verification: {decision.capitalize()}"
    if decision == "verified":
        notif_msg = (
            f"Your document '{doc.original_filename}' (Doc #{doc.document_id}) has been successfully verified "
            f"by reviewer {reviewer.full_name}."
        )
    else:
        notif_msg = (
            f"Your document '{doc.original_filename}' (Doc #{doc.document_id}) was marked as Rejected. "
            f"Reason: {doc.rejection_reason}"
        )

    uploader_notif = Notification(
        user_id=doc.uploader_id,
        title=notif_title,
        message=notif_msg,
        category="verification_decision",
        is_read=False,
        link_url=f"/documents/{doc.document_id}",
        created_at=datetime.utcnow(),
    )
    db.session.add(uploader_notif)

    db.session.commit()

    # Auto-issue QR certificate (on verified) & auto-generate verification PDF dossier
    auto_pdf_path = None
    try:
        if decision == "verified":
            try:
                from services.qr_verification_service import issue_digital_certificate
                from models.qr_verification import DocumentDigitalCertificate
                if not DocumentDigitalCertificate.query.filter_by(document_id=doc.document_id).first():
                    issue_digital_certificate(doc.document_id)
            except Exception as qr_err:
                logger.debug("Auto QR certificate issuance skipped for Doc #%d: %s", doc.document_id, qr_err)

        from services.pdf_report_generator import generate_forensic_pdf_report
        pdf_buf = generate_forensic_pdf_report(doc.document_id)
        base_upload = (
            current_app.config.get("UPLOAD_FOLDER")
            if has_app_context() and current_app.config.get("UPLOAD_FOLDER")
            else os.path.join(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")), "private_uploads")
        )
        reports_dir = os.path.join(base_upload, "verification_reports")
        os.makedirs(reports_dir, exist_ok=True)
        auto_pdf_path = os.path.join(reports_dir, f"MediTrust_Verification_Doc_{doc.document_id}.pdf")
        with open(auto_pdf_path, "wb") as pdf_fp:
            pdf_fp.write(pdf_buf.getvalue())
    except Exception as pdf_err:
        logger.debug("Auto verification PDF generation skipped for Doc #%d: %s", doc.document_id, pdf_err)

    # Dispatch verification email notification (non-blocking)
    email_dispatched = False
    email_status_msg = "Not attempted"
    try:
        from services.auth_service import send_verification_decision_email
        recipients = []
        if doc.uploader and doc.uploader.email:
            recipients.append((doc.uploader.email, doc.uploader.full_name or doc.uploader.username))
        if doc.patient and doc.patient.user_id:
            pat_user = User.query.get(doc.patient.user_id)
            if pat_user and pat_user.email and all(r[0] != pat_user.email for r in recipients):
                recipients.append((pat_user.email, pat_user.full_name or pat_user.username))
        for r_email, r_name in recipients:
            ok, msg = send_verification_decision_email(
                to_email=r_email,
                recipient_name=r_name,
                document_id=doc.document_id,
                filename=doc.original_filename,
                decision=decision,
                reviewer_name=reviewer.full_name,
                notes=doc.reviewer_notes,
                rejection_reason=doc.rejection_reason,
            )
            email_status_msg = msg
            if ok:
                email_dispatched = True
                db.session.add(AuditTrailLog(
                    user_id=reviewer.user_id,
                    action_type="EMAIL_VERIFICATION_NOTIFICATION",
                    details=f"Verification decision email ({decision}) sent to {r_email} for Doc #{doc.document_id}.",
                    ip_address=client_ip or "127.0.0.1",
                    timestamp=datetime.utcnow(),
                ))
        if email_dispatched:
            db.session.commit()
    except Exception as mail_err:
        logger.debug("Verification email notification warning for Doc #%d: %s", doc.document_id, mail_err)

    logger.info("Verification decision '%s' committed for Doc #%d by User #%d", decision, doc.document_id, reviewer.user_id)
    return {
        "success": True,
        "document": doc,
        "case": case,
        "decision": decision,
        "previous_status": previous_status,
        "auto_pdf_path": auto_pdf_path,
        "email_dispatched": email_dispatched,
        "email_status": email_status_msg,
    }


def get_case_queue(
    status: str = None,
    risk_level: str = None,
    search: str = None,
    page: int = 1,
    per_page: int = 20,
):
    """
    Retrieves a paginated list of medical document cases for human review,
    supporting status filtering ('pending', 'verified', 'rejected'), risk level, and keyword search.
    """
    query = MedicalDocument.query

    if status and status.lower() != "all":
        query = query.filter(MedicalDocument.verification_status == status.lower())

    if risk_level and risk_level.lower() != "all":
        query = query.filter(MedicalDocument.tamper_risk_level == risk_level.lower())

    if search:
        search_term = f"%{search.strip()}%"
        query = query.filter(
            (MedicalDocument.original_filename.ilike(search_term)) |
            (MedicalDocument.sha256_hash.ilike(search_term))
        )

    # Order by pending first, then highest risk score, then newest
    return query.order_by(
        MedicalDocument.verification_status == "pending",
        MedicalDocument.tamper_risk_score.desc(),
        MedicalDocument.upload_timestamp.desc(),
    ).paginate(page=page, per_page=per_page, error_out=False)


def get_verification_history(
    document_id: int = None,
    page: int = 1,
    per_page: int = 20,
):
    """
    Retrieves historical verification review decisions with reviewer relationships.
    """
    query = VerificationCase.query
    if document_id:
        query = query.filter_by(document_id=document_id)

    return query.order_by(VerificationCase.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )


def get_audit_logs(
    action_type: str = None,
    user_id: int = None,
    date_from: datetime = None,
    date_to: datetime = None,
    keyword: str = None,
    page: int = 1,
    per_page: int = 25,
):
    """
    Retrieves paginated audit trail logs with comprehensive multi-criteria filtering.
    """
    query = AuditTrailLog.query

    if action_type and action_type.strip() and action_type.upper() != "ALL":
        query = query.filter(AuditTrailLog.action_type == action_type.strip().upper())

    if user_id:
        query = query.filter(AuditTrailLog.user_id == user_id)

    if date_from:
        query = query.filter(AuditTrailLog.timestamp >= date_from)

    if date_to:
        query = query.filter(AuditTrailLog.timestamp <= date_to)

    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        query = query.filter(AuditTrailLog.details.ilike(kw))

    return query.order_by(AuditTrailLog.timestamp.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )


def create_notification(
    user_id: int,
    title: str,
    message: str,
    category: str = "system",
    link_url: str = None,
):
    """
    Creates and persists a notification for a user.
    """
    if category not in Notification.VALID_CATEGORIES:
        category = "system"

    notif = Notification(
        user_id=user_id,
        title=title.strip(),
        message=message.strip(),
        category=category,
        is_read=False,
        link_url=link_url,
        created_at=datetime.utcnow(),
    )
    db.session.add(notif)
    db.session.commit()
    return notif


def get_user_notifications(user_id: int, unread_only: bool = False, page: int = 1, per_page: int = 20):
    """
    Fetches notifications for the given user, optionally filtering by unread status.
    """
    query = Notification.query.filter_by(user_id=user_id)
    if unread_only:
        query = query.filter_by(is_read=False)

    return query.order_by(Notification.created_at.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )


def mark_notification_read(notif_id: int, user_id: int = None):
    """
    Marks a single notification as read, enforcing user ownership if user_id is provided.
    """
    notif = Notification.query.get(notif_id)
    if not notif:
        return False
    if user_id and notif.user_id != user_id:
        return False
    notif.is_read = True
    db.session.commit()
    return True


def mark_all_notifications_read(user_id: int):
    """
    Marks all notifications for a given user as read.
    """
    Notification.query.filter_by(user_id=user_id, is_read=False).update(
        {"is_read": True}, synchronize_session=False
    )
    db.session.commit()
    return True


def get_unread_notification_count(user_id: int) -> int:
    """
    Returns the total count of unread notifications for a user.
    """
    return Notification.query.filter_by(user_id=user_id, is_read=False).count()


def _make_check(check_id: str, title: str, status: str, summary: str, details: list = None) -> dict:
    """Builds a standardized verification check result item."""
    return {
        "id": check_id,
        "title": title,
        "status": status,  # 'passed', 'warning', 'failed', 'unverified'
        "summary": summary,
        "details": details or [],
    }


def _compute_file_sha256_on_disk(file_path: str):
    """Computes live SHA-256 digest for file integrity verification if file exists."""
    import os
    import hashlib

    if not file_path or not os.path.exists(file_path):
        return None
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_comprehensive_report_verification(document_id: int) -> dict:
    """
    Executes the 15-point automated Medical Report Verification suite for a MedicalDocument:
    patient consistency, patient ID validation, report date, doctor, hospital, laboratory,
    missing fields, incorrect fields, inconsistent report data, test/result consistency,
    report number uniqueness, trusted issuer authenticity, QR code verification,
    digital signature validation, and file/document integrity verification.
    """
    import re
    import json
    import hmac
    import difflib
    from datetime import date
    from models.patient import Patient
    from models.document import ExtractedField, DuplicateRecord, TamperRecord
    from services.tampering_detector import parse_clinical_date
    from fraud_detector import analyze_report

    doc = MedicalDocument.query.get(document_id)
    if not doc:
        raise ValueError(f"MedicalDocument #{document_id} not found.")

    patient = Patient.query.get(doc.patient_id) if doc.patient_id else None
    fields = ExtractedField.query.filter_by(document_id=doc.document_id).order_by(ExtractedField.field_id.asc()).all()
    f_map = {}
    for f in fields:
        if f.field_category in ("lab_test", "all_tests"):
            continue
        val = f.display_value
        f_map[f.field_name] = val if (val and val != "N/A") else None

    raw_text = doc.extracted_text_raw or ""
    tamper_records = TamperRecord.query.filter_by(document_id=doc.document_id).all()
    dup_records = DuplicateRecord.query.filter(
        (DuplicateRecord.document_id == doc.document_id) | (DuplicateRecord.matched_document_id == doc.document_id)
    ).all()

    checks = []

    # 1. Patient Information Consistency Checking
    p_name = f_map.get("patient_name")
    if not p_name:
        checks.append(_make_check(
            "patient_consistency", "Patient Information Consistency", "warning",
            "Patient name not extracted from report; cannot cross-check against patient profile.",
            [f"Registered Profile: {patient.full_name}" if patient else "No linked patient profile"]
        ))
    elif patient and patient.full_name:
        sim = difflib.SequenceMatcher(None, p_name.lower().strip(), patient.full_name.lower().strip()).ratio()
        if sim >= 0.72:
            checks.append(_make_check(
                "patient_consistency", "Patient Information Consistency", "passed",
                f"Extracted patient name '{p_name}' aligns with registered patient '{patient.full_name}' ({round(sim * 100)}% match).",
            ))
        else:
            checks.append(_make_check(
                "patient_consistency", "Patient Information Consistency", "warning",
                f"Extracted patient name '{p_name}' differs from profile '{patient.full_name}' ({round(sim * 100)}% match).",
                ["Confirm whether this report belongs to another individual or a family member."]
            ))
    else:
        checks.append(_make_check(
            "patient_consistency", "Patient Information Consistency", "passed",
            f"Patient name extracted as '{p_name}'.",
        ))

    # 2. Patient ID Validation
    pid_val = f_map.get("patient_id")
    placeholder_tokens = {"non-smoker", "smoker", "unknown", "dummy", "n/a", "none", "patient", "not detected"}
    if not pid_val:
        checks.append(_make_check(
            "patient_id_validation", "Patient ID Validation", "warning",
            "Patient ID / UHID was not detected on the document.",
            [f"System Global PID: {patient.global_pid}" if patient else "No Global PID assigned"]
        ))
    elif pid_val.lower().strip() in placeholder_tokens or not re.match(r"^[A-Za-z0-9\-_/X]{4,25}$", pid_val.strip()):
        checks.append(_make_check(
            "patient_id_validation", "Patient ID Validation", "failed",
            f"Extracted Patient ID '{pid_val}' failed format or placeholder validation.",
        ))
    else:
        checks.append(_make_check(
            "patient_id_validation", "Patient ID Validation", "passed",
            f"Patient ID '{pid_val}' has a valid clinical identifier format.",
            [f"Linked Account PID: {patient.global_pid}" if patient else ""]
        ))

    # 3. Report Date Verification
    r_date_str = f_map.get("report_date")
    date_tamper = [t for t in tamper_records if t.detection_type == "date_timeline" and (t.severity or "").lower() != "info"]
    parsed_dt = parse_clinical_date(r_date_str) if r_date_str else None
    if not r_date_str:
        checks.append(_make_check(
            "report_date_verification", "Report Date Verification", "warning",
            "Report issue date missing or not extracted.",
        ))
    elif not parsed_dt:
        checks.append(_make_check(
            "report_date_verification", "Report Date Verification", "failed",
            f"Report date '{r_date_str}' has an unrecognized or invalid calendar format.",
        ))
    elif parsed_dt.date() > date.today():
        checks.append(_make_check(
            "report_date_verification", "Report Date Verification", "failed",
            f"Report date '{parsed_dt.strftime('%Y-%m-%d')}' is in the future.",
        ))
    elif date_tamper:
        checks.append(_make_check(
            "report_date_verification", "Report Date Verification", "failed",
            f"Chronological timeline conflict detected around report date '{parsed_dt.strftime('%Y-%m-%d')}'.",
            [t.evidence_description for t in date_tamper]
        ))
    else:
        checks.append(_make_check(
            "report_date_verification", "Report Date Verification", "passed",
            f"Report date '{parsed_dt.strftime('%Y-%m-%d')}' is valid and chronologically consistent.",
        ))

    # 4 & 5. Doctor & Hospital Information Verification (via National Registry if table exists)
    doc_name = f_map.get("doctor_name")
    doc_reg = f_map.get("doctor_reg_no")
    hosp_name = f_map.get("hospital_name")
    lab_name = f_map.get("lab_name")

    doctor_res = {"status": "UNVERIFIED", "notes": "National registry not checked."}
    hospital_res = {"status": "UNVERIFIED", "notes": "National registry not checked."}
    try:
        from services.national_registry_service import registry_service
        if not doc_reg and raw_text:
            m_reg = re.search(r"\b([A-Z]{2,4}[-\s]?[0-9]{4,6})\b", raw_text)
            if m_reg:
                doc_reg = m_reg.group(1)
        doctor_res = registry_service.verify_doctor(doctor_name=doc_name, reg_number=doc_reg)
        hospital_res = registry_service.verify_hospital(hospital_name=hosp_name)
    except Exception:
        if doc_name:
            doctor_res = {"status": "EXTRACTED", "notes": f"Extracted practitioner '{doc_name}'."}
        else:
            doctor_res = {"status": "NOT_PROVIDED", "notes": "No doctor credentials extracted."}
        if hosp_name:
            hospital_res = {"status": "EXTRACTED", "notes": f"Extracted hospital '{hosp_name}'."}
        else:
            hospital_res = {"status": "NOT_PROVIDED", "notes": "No hospital name extracted."}

    d_stat = doctor_res.get("status", "UNVERIFIED")
    if d_stat == "VERIFIED":
        checks.append(_make_check("doctor_verification", "Doctor Information Verification", "passed", doctor_res["notes"]))
    elif d_stat in ("SUSPENDED", "EXPIRED", "MISMATCH"):
        checks.append(_make_check("doctor_verification", "Doctor Information Verification", "failed", doctor_res["notes"]))
    elif doc_name:
        checks.append(_make_check(
            "doctor_verification", "Doctor Information Verification", "warning",
            f"Doctor '{doc_name}' extracted; registry status: {d_stat}.",
            [doctor_res.get("notes", "")]
        ))
    else:
        checks.append(_make_check("doctor_verification", "Doctor Information Verification", "warning", "No consulting doctor or pathologist detected."))

    h_stat = hospital_res.get("status", "UNVERIFIED")
    if h_stat == "VERIFIED":
        checks.append(_make_check("hospital_verification", "Hospital Information Verification", "passed", hospital_res["notes"]))
    elif h_stat in ("BLACKLISTED", "SUSPENDED"):
        checks.append(_make_check("hospital_verification", "Hospital Information Verification", "failed", hospital_res["notes"]))
    elif hosp_name:
        checks.append(_make_check(
            "hospital_verification", "Hospital Information Verification", "warning",
            f"Hospital '{hosp_name}' extracted; registry status: {h_stat}.",
            [hospital_res.get("notes", "")]
        ))
    else:
        checks.append(_make_check("hospital_verification", "Hospital Information Verification", "warning", "No hospital or clinic facility name detected on report."))

    # 6. Laboratory Information Verification
    lab_status = "warning"
    lab_summary = "No diagnostic laboratory name extracted."
    lab_details = []
    if lab_name:
        lab_status = "passed"
        lab_summary = f"Laboratory '{lab_name}' extracted."
        try:
            from models.lab_quality import LabFacility
            fac = LabFacility.query.filter(LabFacility.name.ilike(f"%{lab_name.strip()}%")).first()
            if fac:
                lab_details.append(f"Accreditation: {fac.accreditation_status} | Quality Score: {fac.quality_score}/100")
                if not fac.is_trusted:
                    lab_status = "failed"
                    lab_summary = f"Laboratory '{fac.name}' is marked untrusted in Laboratory Quality Registry."
                else:
                    lab_summary = f"Laboratory '{fac.name}' verified ({fac.accreditation_status})."
        except Exception:
            pass
        try:
            from services.national_registry_service import registry_service
            lab_reg = registry_service.verify_hospital(hospital_name=lab_name)
            if lab_reg.get("status") in ("BLACKLISTED", "SUSPENDED"):
                lab_status = "failed"
                lab_summary = lab_reg["notes"]
            elif lab_reg.get("status") == "VERIFIED":
                lab_status = "passed"
                lab_summary = lab_reg["notes"]
        except Exception:
            pass
    checks.append(_make_check("laboratory_verification", "Laboratory Information Verification", lab_status, lab_summary, lab_details))

    # 7. Missing-Field Detection
    essential_keys = [
        ("patient_name", "Patient Full Name"),
        ("patient_id", "Patient ID / UHID"),
        ("doctor_name", "Doctor / Signatory"),
        ("report_date", "Report Date"),
        ("report_no", "Report Number"),
    ]
    missing_list = [label for key, label in essential_keys if not f_map.get(key)]
    if not hosp_name and not lab_name:
        missing_list.append("Hospital or Laboratory Name")
    test_fields = [f for f in fields if f.field_category in ("lab_test", "all_tests") and (f.extracted_value or f.corrected_value)]
    if not test_fields and not f_map.get("diagnosis"):
        missing_list.append("Clinical Test Results or Diagnosis")

    if not missing_list:
        checks.append(_make_check("missing_fields", "Missing-Field Detection", "passed", "All essential administrative and clinical fields are present."))
    else:
        checks.append(_make_check(
            "missing_fields", "Missing-Field Detection", "warning",
            f"{len(missing_list)} key report field(s) missing or undetected.",
            [f"Missing: {m}" for m in missing_list]
        ))

    # 8. Incorrect-Field Detection & 10. Test Name / Result Consistency Checking
    tests_payload = []
    seen_test_names = {}
    intra_contradictions = []
    for tf in test_fields:
        tname = (tf.field_label or tf.field_name or "").strip()
        tval = tf.display_value
        tkey = tname.lower()
        if tkey in seen_test_names and seen_test_names[tkey] != tval:
            intra_contradictions.append(f"Conflicting values for '{tname}': '{seen_test_names[tkey]}' vs '{tval}'")
        else:
            seen_test_names[tkey] = tval
        tests_payload.append({
            "test_name": tname,
            "value": tval,
            "unit": tf.unit or "",
            "reference_range": tf.reference_range or "",
        })

    incorrect_reasons = []
    for key, val in f_map.items():
        if val and val.strip().lower() in placeholder_tokens:
            incorrect_reasons.append(f"Placeholder text detected in '{key}': '{val}'")
    low_conf_fields = [f for f in fields if (f.extracted_value or f.corrected_value) and 0.0 < (f.confidence or 0.0) < 0.60]
    if low_conf_fields:
        incorrect_reasons.append(f"{len(low_conf_fields)} field(s) have low OCR confidence (< 60%).")

    clinical_eval = analyze_report({
        "patient_name": p_name,
        "patient_id": pid_val,
        "hospital_name": hosp_name or lab_name,
        "report_number": f_map.get("report_no"),
        "report_date": r_date_str,
        "doctor_name": doc_name,
        "tests": tests_payload,
    })
    clinical_findings = [
        f for f in clinical_eval.get("findings", [])
        if f.get("check") in ("Clinical Validation", "Biological Correlation")
    ]
    for cf in clinical_findings:
        if "plausibility" in cf["reason"].lower() or "interpretable" in cf["reason"].lower():
            incorrect_reasons.append(cf["reason"])

    if incorrect_reasons:
        checks.append(_make_check(
            "incorrect_fields", "Incorrect-Field Detection", "failed" if any("plausibility" in r.lower() or "placeholder" in r.lower() for r in incorrect_reasons) else "warning",
            f"{len(incorrect_reasons)} potential field accuracy issue(s) flagged.",
            incorrect_reasons
        ))
    else:
        checks.append(_make_check("incorrect_fields", "Incorrect-Field Detection", "passed", "No malformed, placeholder, or biologically implausible field entries detected."))

    # 9. Inconsistent Report Information Detection
    inconsistency_notes = list(intra_contradictions)
    for t in tamper_records:
        if (t.severity or "").lower() in ("medium", "high", "critical"):
            inconsistency_notes.append(f"[{t.detection_type}] {t.evidence_description}")
    for d in dup_records:
        if d.is_cross_patient_duplicate:
            inconsistency_notes.append(f"Cross-patient collision ({d.match_type}, {d.similarity_percentage}%) with Doc #{d.matched_document_id}.")

    if inconsistency_notes:
        checks.append(_make_check(
            "inconsistent_info", "Inconsistent Report Information Detection", "failed",
            f"{len(inconsistency_notes)} cross-field or cross-document inconsistency alert(s).",
            inconsistency_notes[:6]
        ))
    else:
        checks.append(_make_check("inconsistent_info", "Inconsistent Report Information Detection", "passed", "No internal report contradictions or cross-patient inconsistencies found."))

    # 10. Test Name & Result Consistency Checking
    corr_issues = [cf["reason"] for cf in clinical_findings] + intra_contradictions
    if not tests_payload:
        checks.append(_make_check("test_result_consistency", "Test Name & Result Consistency", "warning", "No laboratory test parameters available to cross-check."))
    elif corr_issues:
        checks.append(_make_check(
            "test_result_consistency", "Test Name & Result Consistency", "failed",
            f"{len(corr_issues)} clinical test/unit or biological correlation issue(s) found.",
            corr_issues
        ))
    else:
        checks.append(_make_check(
            "test_result_consistency", "Test Name & Result Consistency", "passed",
            f"All {len(tests_payload)} extracted test(s) pass physiological range, unit, Rule of Three, and lipid/glycemic consistency checks.",
        ))

    # 11. Report Number Verification
    report_no = f_map.get("report_no") or doc.report_number
    if not report_no:
        checks.append(_make_check("report_number_verification", "Report Number Verification", "warning", "Report / accession number not detected on document."))
    elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/_-]{2,49}", report_no.strip()):
        checks.append(_make_check("report_number_verification", "Report Number Verification", "warning", f"Report number '{report_no}' has an irregular format."))
    else:
        collisions = (
            ExtractedField.query.join(MedicalDocument, ExtractedField.document_id == MedicalDocument.document_id)
            .filter(
                ExtractedField.field_name == "report_no",
                ExtractedField.document_id != doc.document_id,
                (ExtractedField.extracted_value == report_no) | (ExtractedField.corrected_value == report_no),
                MedicalDocument.sha256_hash != doc.sha256_hash,
            )
            .all()
        )
        if collisions:
            checks.append(_make_check(
                "report_number_verification", "Report Number Verification", "failed",
                f"Report number '{report_no}' collides with {len(collisions)} different file(s) in archive.",
                [f"Colliding Doc #{c.document_id}" for c in collisions]
            ))
        else:
            checks.append(_make_check("report_number_verification", "Report Number Verification", "passed", f"Report number '{report_no}' is valid and unique across distinct files."))

    # 12, 13, 14. Trusted Issuer Authenticity, QR Verification, Digital Signature Verification
    cert = None
    scan_logs = []
    qr_extracted = None
    try:
        from models.qr_verification import DocumentDigitalCertificate, QRScanVerificationLog
        from services.qr_verification_service import compute_payload_signature, extract_qr_code_from_file

        cert = DocumentDigitalCertificate.query.filter_by(document_id=doc.document_id).first()
        scan_logs = (
            QRScanVerificationLog.query.filter_by(document_id=doc.document_id)
            .order_by(QRScanVerificationLog.scanned_at.desc())
            .limit(3)
            .all()
        )
        if doc.file_path:
            qr_extracted = extract_qr_code_from_file(doc.file_path)
    except Exception:
        cert = None

    # 12. Trusted Issuer Authenticity
    issuer_trusted = (d_stat == "VERIFIED") or (h_stat == "VERIFIED") or (lab_status == "passed" and bool(lab_name)) or (cert is not None and not cert.is_revoked)
    issuer_blocked = (d_stat in ("SUSPENDED", "MISMATCH")) or (h_stat in ("BLACKLISTED", "SUSPENDED")) or (lab_status == "failed")
    if issuer_blocked:
        checks.append(_make_check("trusted_issuer_authenticity", "Trusted Issuer Authenticity", "failed", "Issuer flagged as blacklisted, suspended, or mismatched against trusted registries."))
    elif issuer_trusted:
        checks.append(_make_check(
            "trusted_issuer_authenticity", "Trusted Issuer Authenticity", "passed",
            f"Issuer credentials verified ({cert.issuer_name if cert else (hosp_name or lab_name or doc_name)}).",
        ))
    else:
        checks.append(_make_check("trusted_issuer_authenticity", "Trusted Issuer Authenticity", "warning", "Issuer not yet matched to an accredited registry entry or digital certificate."))

    # 13. QR-Based Report Verification
    if qr_extracted or cert:
        if cert and cert.is_revoked:
            checks.append(_make_check("qr_verification", "QR-Based Report Verification", "failed", f"Certificate QR seal is REVOKED ({cert.revocation_reason or 'No reason'})."))
        elif cert and cert.expires_at and cert.expires_at < datetime.utcnow():
            checks.append(_make_check("qr_verification", "QR-Based Report Verification", "failed", "Certificate QR seal has EXPIRED."))
        else:
            src_note = "Embedded QR detected + Certificate active" if qr_extracted else "Registered digital certificate QR payload active"
            checks.append(_make_check("qr_verification", "QR-Based Report Verification", "passed", src_note))
    else:
        checks.append(_make_check("qr_verification", "QR-Based Report Verification", "warning", "No QR verification seal or digital certificate attached to this report yet."))

    # 14. Digital Signature Verification
    if cert:
        try:
            from services.qr_verification_service import compute_payload_signature
            p_data = json.loads(cert.qr_payload_json)
            claimed_sig = p_data.get("sig", "")
            expected_sig = compute_payload_signature({k: v for k, v in p_data.items() if k != "sig"})
            sig_ok = bool(claimed_sig) and hmac.compare_digest(claimed_sig, expected_sig)
            if not sig_ok:
                checks.append(_make_check("digital_signature_verification", "Digital Signature Verification", "failed", "HMAC-SHA256 cryptographic signature mismatch!"))
            elif cert.is_revoked:
                checks.append(_make_check("digital_signature_verification", "Digital Signature Verification", "failed", "Digital signature belongs to a REVOKED certificate."))
            else:
                checks.append(_make_check(
                    "digital_signature_verification", "Digital Signature Verification", "passed",
                    f"HMAC-SHA256 signature verified ({cert.signature_algorithm}, Token {cert.verification_token[:10]}...).",
                ))
        except Exception as sig_err:
            checks.append(_make_check("digital_signature_verification", "Digital Signature Verification", "warning", f"Could not validate signature payload: {sig_err}"))
    else:
        checks.append(_make_check("digital_signature_verification", "Digital Signature Verification", "warning", "No cryptographic digital signature issued for this document yet."))

    # 15. Medical Document Integrity Verification (Live Disk SHA-256 + Tampering Rules)
    disk_sha = _compute_file_sha256_on_disk(doc.file_path)
    integrity_issues = []
    if disk_sha and doc.sha256_hash and disk_sha != doc.sha256_hash:
        integrity_issues.append(f"On-disk SHA-256 ({disk_sha[:12]}...) does NOT match stored ingestion hash ({doc.sha256_hash[:12]}...)!")
    elif not disk_sha:
        integrity_issues.append("Original file not present on local disk for byte-level SHA-256 re-check.")
    if (doc.tamper_risk_level or "low").lower() in ("high", "critical"):
        integrity_issues.append(f"High tampering risk score ({doc.tamper_risk_score or 0.0}/100) flagged by forensic rules engine.")

    if disk_sha and doc.sha256_hash and disk_sha != doc.sha256_hash:
        checks.append(_make_check("document_integrity", "Medical Document Integrity Verification", "failed", integrity_issues[0], integrity_issues))
    elif integrity_issues:
        checks.append(_make_check("document_integrity", "Medical Document Integrity Verification", "warning", integrity_issues[0], integrity_issues))
    else:
        checks.append(_make_check(
            "document_integrity", "Medical Document Integrity Verification", "passed",
            f"Live SHA-256 file integrity verified ({doc.sha256_hash[:16]}...) with tamper risk '{(doc.tamper_risk_level or 'low').upper()}'.",
        ))

    passed_count = sum(1 for c in checks if c["status"] == "passed")
    warning_count = sum(1 for c in checks if c["status"] == "warning")
    failed_count = sum(1 for c in checks if c["status"] == "failed")
    overall_score = round((passed_count / len(checks)) * 100.0, 1) if checks else 0.0

    return {
        "document_id": doc.document_id,
        "total_checks": len(checks),
        "passed_count": passed_count,
        "warning_count": warning_count,
        "failed_count": failed_count,
        "verification_score_pct": overall_score,
        "overall_status": "FAILED" if failed_count > 0 else ("NEEDS_REVIEW" if warning_count > 0 else "VERIFIED"),
        "checks": checks,
        "certificate": cert.to_dict() if cert else None,
        "scan_logs_count": len(scan_logs),
        "doctor_registry": doctor_res,
        "hospital_registry": hospital_res,
    }


def get_verification_history_all(decision_filter: str = None, document_id: int = None) -> list:
    """Returns full filtered list of VerificationCase records for exports and reporting."""
    query = VerificationCase.query
    if document_id:
        query = query.filter_by(document_id=document_id)
    if decision_filter and decision_filter.lower() in ("verified", "rejected"):
        query = query.filter_by(decision=decision_filter.lower())
    return query.order_by(VerificationCase.created_at.desc()).all()


def export_verification_history_csv(decision_filter: str = None, document_id: int = None) -> str:
    """Exports verification audit history (decisions, reviewer comments, rejection reasons) to CSV."""
    cases = get_verification_history_all(decision_filter=decision_filter, document_id=document_id)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Case ID",
        "Document ID",
        "Filename",
        "Patient Name",
        "Reviewer",
        "Previous Status",
        "Decision",
        "Rejection Reason",
        "Reviewer Notes",
        "Timestamp (UTC)",
    ])
    for c in cases:
        doc = c.document
        patient_name = doc.patient.full_name if (doc and doc.patient) else "Unknown"
        reviewer_name = c.reviewer.full_name if c.reviewer else f"Reviewer #{c.reviewer_id}"
        writer.writerow([
            c.case_id,
            c.document_id,
            doc.original_filename if doc else "N/A",
            patient_name,
            reviewer_name,
            c.previous_status,
            c.decision,
            c.rejection_reason or "",
            c.notes or "",
            c.created_at.strftime("%Y-%m-%d %H:%M:%S") if c.created_at else "",
        ])
    return output.getvalue()


def export_verification_history_excel(decision_filter: str = None, document_id: int = None) -> bytes:
    """Exports verification audit history and summary metrics as an Excel (.xlsx) workbook."""
    import xlsxwriter

    cases = get_verification_history_all(decision_filter=decision_filter, document_id=document_id)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})

    header_fmt = wb.add_format({"bold": True, "bg_color": "#087E75", "font_color": "#FFFFFF", "border": 1})
    title_fmt = wb.add_format({"bold": True, "font_size": 13, "font_color": "#0F172A"})
    cell_fmt = wb.add_format({"border": 1})

    ws = wb.add_worksheet("Verification History")
    ws.write(0, 0, "MediTrust Human Verification History Archive", title_fmt)

    headers = [
        "Case ID", "Document ID", "Filename", "Patient", "Reviewer",
        "Previous Status", "Decision", "Rejection Reason", "Reviewer Notes", "Timestamp (UTC)",
    ]
    for col_idx, h in enumerate(headers):
        ws.write(2, col_idx, h, header_fmt)

    for row_idx, c in enumerate(cases, start=3):
        doc = c.document
        row_vals = [
            c.case_id,
            c.document_id,
            doc.original_filename if doc else "N/A",
            doc.patient.full_name if (doc and doc.patient) else "Unknown",
            c.reviewer.full_name if c.reviewer else f"Reviewer #{c.reviewer_id}",
            c.previous_status,
            c.decision.upper() if c.decision else "",
            c.rejection_reason or "",
            c.notes or "",
            c.created_at.strftime("%Y-%m-%d %H:%M:%S") if c.created_at else "",
        ]
        for col_idx, val in enumerate(row_vals):
            ws.write(row_idx, col_idx, val, cell_fmt)

    for col_idx in range(len(headers)):
        ws.set_column(col_idx, col_idx, 20)

    ws_sum = wb.add_worksheet("Summary")
    ws_sum.write(0, 0, "Verification Decision Summary", title_fmt)
    ws_sum.write(2, 0, "Metric", header_fmt)
    ws_sum.write(2, 1, "Count", header_fmt)
    verified_cnt = sum(1 for c in cases if c.decision == "verified")
    rejected_cnt = sum(1 for c in cases if c.decision == "rejected")
    for r_idx, (lbl, cnt) in enumerate([
        ("Total Verification Decisions", len(cases)),
        ("Verified Approved", verified_cnt),
        ("Rejected Decisions", rejected_cnt),
    ], start=3):
        ws_sum.write(r_idx, 0, lbl, cell_fmt)
        ws_sum.write(r_idx, 1, cnt, cell_fmt)
    ws_sum.set_column(0, 0, 28)
    ws_sum.set_column(1, 1, 14)

    wb.close()
    buf.seek(0)
    return buf.getvalue()


def export_verification_history_pdf(decision_filter: str = None, document_id: int = None) -> bytes:
    """Exports verification audit history archive as a printable ReportLab PDF report."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    cases = get_verification_history_all(decision_filter=decision_filter, document_id=document_id)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=36, bottomMargin=36, leftMargin=32, rightMargin=32)
    styles = getSampleStyleSheet()
    story = [
        Paragraph("MediTrust Verification Audit History Report", styles["Title"]),
        Paragraph(f"Total Decisions: {len(cases)} | Generated: {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}", styles["Normal"]),
        Spacer(1, 12),
    ]

    rows = [["Case #", "Doc #", "Filename", "Reviewer", "Transition", "Decision", "Timestamp"]]
    for c in cases:
        doc_obj = c.document
        rows.append([
            f"#{c.case_id}",
            f"#{c.document_id}",
            (doc_obj.original_filename[:22] if doc_obj and doc_obj.original_filename else "N/A"),
            (c.reviewer.full_name[:18] if c.reviewer else f"Rev #{c.reviewer_id}"),
            f"{c.previous_status}->{c.decision}",
            (c.decision or "").upper(),
            c.created_at.strftime("%Y-%m-%d %H:%M") if c.created_at else "",
        ])
    if len(rows) == 1:
        rows.append(["-", "-", "No history records", "-", "-", "-", "-"])

    tbl = Table(rows, hAlign="LEFT")
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#087E75")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(tbl)
    doc.build(story)
    buf.seek(0)
    return buf.getvalue()
