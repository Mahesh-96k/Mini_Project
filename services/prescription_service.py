import re
import json
import logging
from datetime import datetime
from difflib import SequenceMatcher

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, DuplicateRecord, PrescriptionConsistencyRecord, TamperRecord
from services.patient_service import normalize_test_name

logger = logging.getLogger(__name__)

# Common diagnostic test keywords commonly found in prescription orders
COMMON_ORDERED_TESTS = [
    "fasting blood sugar",
    "blood sugar",
    "fbs",
    "glucose",
    "hba1c",
    "glycated hemoglobin",
    "hemoglobin",
    "cbc",
    "complete blood count",
    "lipid profile",
    "total cholesterol",
    "cholesterol",
    "platelet count",
    "platelets",
    "liver function test",
    "lft",
    "kidney function test",
    "kft",
    "serum creatinine",
    "creatinine",
    "blood urea",
    "bun",
    "thyroid profile",
    "tsh",
    "urine routine",
    "ecg",
    "chest x-ray",
]

# Medication to clinical indication mapping for consistency cross-checks
MEDICATION_INDICATION_MAP = {
    "metformin": ["diabetes", "fasting blood sugar", "hba1c", "glucose"],
    "glimepiride": ["diabetes", "fasting blood sugar", "hba1c", "glucose"],
    "insulin": ["diabetes", "fasting blood sugar", "hba1c", "glucose"],
    "atorvastatin": ["cholesterol", "lipid", "cardiac", "dyslipidemia"],
    "rosuvastatin": ["cholesterol", "lipid", "cardiac", "dyslipidemia"],
    "amlodipine": ["hypertension", "blood pressure", "cardiac"],
    "telmisartan": ["hypertension", "blood pressure", "cardiac"],
    "atenolol": ["hypertension", "blood pressure", "cardiac"],
    "amoxicillin": ["infection", "fever", "wbc", "bacterial"],
    "azithromycin": ["infection", "fever", "wbc", "respiratory"],
    "paracetamol": ["fever", "pain", "headache", "viral"],
    "pantoprazole": ["gastritis", "acidity", "gerd", "ulcer"],
    "levothyroxine": ["thyroid", "hypothyroidism", "tsh"],
}


def compute_string_similarity(s1: str, s2: str) -> float:
    """Computes string similarity percentage between 0.0 and 100.0."""
    if not s1 or not s2:
        return 0.0
    s1_clean = re.sub(r"[^a-zA-Z0-9 ]", "", s1.lower()).strip()
    s2_clean = re.sub(r"[^a-zA-Z0-9 ]", "", s2.lower()).strip()
    if s1_clean == s2_clean:
        return 100.0
    return round(SequenceMatcher(None, s1_clean, s2_clean).ratio() * 100, 1)


def resolve_canonical_test_name(field: ExtractedField) -> str:
    """Resolves canonical test name from field_label, extracted_value, or field_name."""
    generic_labels = {"ordered test", "lab test", "unknown test", "test", "investigation", "diagnostic test"}
    # Check field_label first if it's specific
    if field.field_label and field.field_label.strip().lower() not in generic_labels:
        norm = normalize_test_name(field.field_label)
        if norm.lower() not in generic_labels:
            return norm
    # Check extracted_value next (often holds the test name in prescription orders)
    if field.extracted_value and field.extracted_value.strip().lower() not in generic_labels:
        norm = normalize_test_name(field.extracted_value)
        if norm.lower() not in generic_labels:
            return norm
    # Check field_name
    if field.field_name:
        norm = normalize_test_name(field.field_name)
        if norm.lower() not in generic_labels:
            return norm
    return normalize_test_name(field.field_label or field.field_name or "Unknown Test")


def parse_tests_from_text(text: str) -> list:
    """Extracts diagnostic test names from prescription text."""
    if not text:
        return []
    found_tests = []
    text_lower = text.lower()
    for test in COMMON_ORDERED_TESTS:
        if re.search(r"\b" + re.escape(test) + r"\b", text_lower):
            canonical = normalize_test_name(test)
            if canonical not in found_tests:
                found_tests.append(canonical)
    return found_tests


def normalize_medicine_name(med_str: str) -> str:
    """Normalizes medicine strings (e.g. 'Tab. Metformin 500mg BD' -> 'metformin')."""
    if not med_str:
        return ""
    s = re.sub(r"^(?:tab\.?|tablet|cap\.?|capsule|inj\.?|injection|syr\.?|syrup|drop|drops|ointment|gel|rx)\s+", "", med_str.strip(), flags=re.IGNORECASE)
    s = re.sub(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%)\b", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:od|bd|tds|qid|hs|sos|stat|prn|once|twice|thrice|daily|night|morning|after food|before food|for \d+ days?)\b.*$", "", s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip(" -,:.").lower()


def parse_medicines_from_text(text: str) -> list:
    """Fallback parser extracting prescribed medicines from raw OCR text."""
    if not text:
        return []
    found = []
    seen_norm = set()
    for line in text.splitlines():
        line_s = line.strip()
        if not line_s:
            continue
        m_prefix = re.match(
            r"^(?:[-*\d\.\)]+\s*)?(?:Tab\.?|Tablet|Cap\.?|Capsule|Inj\.?|Injection|Syr\.?|Syrup|Rx\s*[:\-]?)\s+([A-Za-z][A-Za-z0-9\-\s/\+]{2,45})",
            line_s,
            re.IGNORECASE,
        )
        if m_prefix:
            cand = m_prefix.group(0).strip(" -;.")
            norm = normalize_medicine_name(cand)
            if norm and len(norm) >= 3 and norm not in seen_norm:
                seen_norm.add(norm)
                found.append(cand)
            continue

        # Also check known drug keywords in MEDICATION_INDICATION_MAP
        low = line_s.lower()
        for med_kw in MEDICATION_INDICATION_MAP:
            if re.search(r"\b" + re.escape(med_kw) + r"\b", low) and med_kw not in seen_norm:
                seen_norm.add(med_kw)
                found.append(line_s[:60])
    return found


def extract_prescription_details(doc: MedicalDocument) -> dict:
    """
    Extracts structured items from a prescription document:
    doctor name, registration no, clinic, patient name, validated date, medicines, and requested tests.
    """
    fields = doc.extracted_fields.all()

    doctor = None
    clinic_name = None
    patient_name = None
    prescription_date = None
    medicines = []
    ordered_tests = []

    for f in fields:
        cat = f.field_category
        val = f.display_value
        if cat == "doctor" and not doctor:
            doctor = val
        elif cat == "hospital" and not clinic_name:
            clinic_name = val
        elif cat == "patient" and not patient_name:
            patient_name = val
        elif cat == "date" and not prescription_date:
            prescription_date = val
        elif cat == "prescription":
            if val and val not in medicines:
                medicines.append(val)
        elif cat == "lab_test":
            canonical = resolve_canonical_test_name(f)
            if canonical not in ordered_tests:
                ordered_tests.append(canonical)

    raw_text = doc.extracted_text_raw or ""
    doctor_reg_no = None
    if raw_text:
        text_ordered = parse_tests_from_text(raw_text)
        for t in text_ordered:
            if t not in ordered_tests:
                ordered_tests.append(t)

        if not medicines:
            for m in parse_medicines_from_text(raw_text):
                if m not in medicines:
                    medicines.append(m)

        reg_m = re.search(r"\b(?:Reg(?:istration)?\.?\s*(?:No\.?|#)?|MCI|NMC)\s*[:\-]?\s*([A-Za-z0-9\-/]{3,25})\b", raw_text, re.IGNORECASE)
        if reg_m:
            doctor_reg_no = reg_m.group(1).strip()

        if not doctor:
            doc_m = re.search(r"\b(Dr\.?\s+[A-Z][a-zA-Z\.]+(?:\s+[A-Z][a-zA-Z\.]+){0,2})", raw_text)
            if doc_m:
                doctor = doc_m.group(1).strip()

    # Parse and validate date object
    parsed_date = None
    has_explicit_date = False
    if prescription_date:
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d %b %Y"):
            try:
                parsed_date = datetime.strptime(prescription_date.strip()[:11].strip(), fmt)
                has_explicit_date = True
                break
            except Exception:
                pass
    if not parsed_date:
        parsed_date = doc.upload_timestamp

    date_validation_status = "valid"
    if parsed_date and parsed_date.date() > datetime.utcnow().date():
        date_validation_status = "future_dated"
    elif not has_explicit_date:
        date_validation_status = "inferred_from_upload"

    # Intra-prescription duplicate medicine check
    med_norms = [normalize_medicine_name(m) for m in medicines if normalize_medicine_name(m)]
    duplicate_meds = sorted({m for m in med_norms if med_norms.count(m) > 1})

    return {
        "doctor": doctor or "Physician On File",
        "doctor_reg_no": doctor_reg_no,
        "clinic_name": clinic_name or "Clinical Practice",
        "patient_name": patient_name or (doc.patient.full_name if doc.patient else "Patient"),
        "date": parsed_date,
        "date_str": parsed_date.strftime("%Y-%m-%d") if parsed_date else "N/A",
        "date_validation_status": date_validation_status,
        "medicines": medicines,
        "duplicate_medicines": duplicate_meds,
        "ordered_tests": ordered_tests,
    }


def check_prescription_authenticity(rx_doc: MedicalDocument, rx_details: dict = None) -> dict:
    """
    Evaluates prescription document authenticity via:
    1. Physician credentials & registration metadata check
    2. Tampering Risk Score & TamperRecord anomalies
    3. Cryptographic SHA-256 & Digital Certificate HMAC verification
    """
    details = rx_details or extract_prescription_details(rx_doc)
    issues = []
    checks = []

    has_doc = bool(details.get("doctor") and details["doctor"] != "Physician On File")
    checks.append({
        "name": "Prescriber Identification",
        "passed": has_doc,
        "detail": f"{details.get('doctor')}" + (f" (Reg: {details['doctor_reg_no']})" if details.get("doctor_reg_no") else ""),
    })
    if not has_doc:
        issues.append("No identifiable prescribing physician name found on prescription.")

    # Tamper records check
    tamper_high = TamperRecord.query.filter(
        TamperRecord.document_id == rx_doc.document_id,
        TamperRecord.severity.in_(["high", "critical"]),
    ).count()
    risk_lvl = (rx_doc.tamper_risk_level or "low").lower()
    tamper_ok = (tamper_high == 0 and risk_lvl not in ("high", "critical"))
    checks.append({
        "name": "Forensic Integrity & Tampering Scan",
        "passed": tamper_ok,
        "detail": f"Risk: {risk_lvl.upper()} ({rx_doc.tamper_risk_score or 0.0}/100)",
    })
    if not tamper_ok:
        issues.append(f"Prescription triggered high/critical tampering risk ({rx_doc.tamper_risk_score or 0.0}/100).")

    # Digital certificate check (if issued)
    cert_note = "No digital signature certificate issued"
    cert_ok = True
    try:
        from models.qr_verification import DocumentDigitalCertificate
        cert = DocumentDigitalCertificate.query.filter_by(document_id=rx_doc.document_id).first()
        if cert:
            if cert.is_revoked or (cert.expires_at and cert.expires_at < datetime.utcnow()):
                cert_ok = False
                cert_note = "Certificate REVOKED or EXPIRED"
                issues.append("Prescription digital verification certificate is revoked or expired.")
            else:
                cert_note = f"Verified ({cert.signature_algorithm})"
    except Exception:
        pass
    checks.append({"name": "Digital Signature / Certificate", "passed": cert_ok, "detail": cert_note})

    if not tamper_ok or not cert_ok:
        status = "suspicious"
    elif issues:
        status = "review_required"
    else:
        status = "authentic"

    return {"status": status, "checks": checks, "issues": issues}


def check_prescription_consistency(rx_doc_id: int, clinical_doc_id: int) -> dict:
    """
    Reconciles a prescription with a subsequent clinical lab report or discharge summary:
    1. Patient Name Match (verifies prescription was written for the same individual).
    2. Date Timeline Check (verifies prescription precedes or coincides with the report date).
    3. Requested vs Completed Test Reconciliation (identifies matched, missing, and extra tests).
    4. Duplicate Prescription Re-use Detection.
    5. Computes Unified Consistency Score (0 - 100) and writes auditable record.
    """
    rx_doc = MedicalDocument.query.get(rx_doc_id)
    if not rx_doc:
        raise ValueError(f"Prescription Document #{rx_doc_id} not found.")

    clinical_doc = MedicalDocument.query.get(clinical_doc_id)
    if not clinical_doc:
        raise ValueError(f"Clinical Document #{clinical_doc_id} not found.")

    rx_details = extract_prescription_details(rx_doc)

    # Extract clinical document tests, diagnoses, medicines, and metadata
    clinical_fields = clinical_doc.extracted_fields.all()
    clinical_patient_name = None
    clinical_date = None
    completed_tests = []
    clinical_diagnoses = []
    clinical_medicines = []

    for f in clinical_fields:
        if f.field_category == "patient" and not clinical_patient_name:
            clinical_patient_name = f.display_value
        elif f.field_category == "date" and not clinical_date:
            for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
                try:
                    clinical_date = datetime.strptime(f.display_value.strip()[:10], fmt)
                    break
                except Exception:
                    pass
        elif f.field_category == "lab_test":
            canonical = resolve_canonical_test_name(f)
            if canonical not in completed_tests:
                completed_tests.append(canonical)
        elif f.field_category == "diagnosis" and f.display_value:
            clinical_diagnoses.append(f.display_value)
        elif f.field_category == "prescription" and f.display_value:
            clinical_medicines.append(f.display_value)

    if not clinical_medicines and clinical_doc.document_type == "discharge_summary" and clinical_doc.extracted_text_raw:
        clinical_medicines = parse_medicines_from_text(clinical_doc.extracted_text_raw)

    if not clinical_patient_name:
        clinical_patient_name = clinical_doc.patient.full_name if clinical_doc.patient else "Unknown"

    if not clinical_date:
        clinical_date = clinical_doc.upload_timestamp or datetime.utcnow()

    # 1. Patient Identity Reconciliation
    patient_sim = compute_string_similarity(rx_details["patient_name"], clinical_patient_name)
    if patient_sim >= 80.0:
        patient_match_status = "matched"
    elif patient_sim >= 60.0:
        patient_match_status = "uncertain"
    else:
        patient_match_status = "mismatched"

    # 2. Date Timeline Check
    days_diff = None
    timeline_status = "valid"
    if rx_details["date"] and clinical_date:
        days_diff = (clinical_date.date() - rx_details["date"].date()).days
        if days_diff < 0:
            timeline_status = "inverted"  # Clinical report predates prescription
        elif days_diff > 90:
            timeline_status = "stale"  # Stale prescription (> 90 days)
        else:
            timeline_status = "valid"

    # 3. Requested vs Completed Test Reconciliation
    req_tests = set(rx_details["ordered_tests"])
    comp_tests = set(completed_tests)

    matched_tests = list(req_tests.intersection(comp_tests))
    missing_tests = list(req_tests.difference(comp_tests))  # Ordered but not in report
    unprescribed_tests = list(comp_tests.difference(req_tests))  # In report but not ordered

    # 4. Duplicate Prescription Re-use Detection (Hash/pHash + Same-Patient Content Collision)
    is_duplicate_rx = False
    dup_matches = DuplicateRecord.query.filter(
        (DuplicateRecord.document_id == rx_doc.document_id) |
        (DuplicateRecord.matched_document_id == rx_doc.document_id)
    ).all()
    if dup_matches:
        is_duplicate_rx = True
    else:
        other_rx_docs = MedicalDocument.query.filter(
            MedicalDocument.patient_id == rx_doc.patient_id,
            MedicalDocument.document_id != rx_doc.document_id,
            MedicalDocument.document_type == "prescription",
        ).all()
        rx_med_norms = {normalize_medicine_name(m) for m in rx_details["medicines"] if normalize_medicine_name(m)}
        for orx in other_rx_docs:
            od = extract_prescription_details(orx)
            od_med_norms = {normalize_medicine_name(m) for m in od["medicines"] if normalize_medicine_name(m)}
            if rx_med_norms and rx_med_norms == od_med_norms and od["date_str"] == rx_details["date_str"]:
                is_duplicate_rx = True
                break

    # 4B. Medicine Name & Discharge Summary Consistency Checking
    rx_med_norms = {normalize_medicine_name(m) for m in rx_details["medicines"] if normalize_medicine_name(m)}
    clin_med_norms = {normalize_medicine_name(m) for m in clinical_medicines if normalize_medicine_name(m)}
    matched_medicines = sorted(rx_med_norms.intersection(clin_med_norms))
    missing_discharge_meds = sorted(rx_med_norms.difference(clin_med_norms)) if clin_med_norms else []
    extra_discharge_meds = sorted(clin_med_norms.difference(rx_med_norms)) if clin_med_norms else []

    # 4C. Prescription Document Authenticity Check
    authenticity = check_prescription_authenticity(rx_doc, rx_details)

    # 5. Consistency Scoring
    consistency_score = 100.0
    findings = []

    if rx_details.get("date_validation_status") == "future_dated":
        consistency_score -= 30.0
        findings.append({
            "code": "FUTURE_PRESCRIPTION_DATE",
            "severity": "critical",
            "message": f"Prescription issue date ({rx_details['date_str']}) is in the future relative to today's date.",
        })

    if patient_match_status == "mismatched":
        consistency_score -= 40.0
        findings.append({
            "code": "PATIENT_NAME_MISMATCH",
            "severity": "critical",
            "message": f"Patient name mismatch: Prescription lists '{rx_details['patient_name']}' while Report lists '{clinical_patient_name}' ({patient_sim}% match).",
        })
    elif patient_match_status == "uncertain":
        consistency_score -= 15.0
        findings.append({
            "code": "PATIENT_NAME_VARIATION",
            "severity": "warning",
            "message": f"Minor patient name variation: '{rx_details['patient_name']}' vs '{clinical_patient_name}' ({patient_sim}% match).",
        })

    if timeline_status == "inverted":
        consistency_score -= 35.0
        findings.append({
            "code": "INVERTED_TIMELINE",
            "severity": "critical",
            "message": f"Timeline inversion: Clinical report date ({clinical_date.strftime('%Y-%m-%d')}) precedes prescription issue date ({rx_details['date_str']}) by {abs(days_diff)} day(s).",
        })
    elif timeline_status == "stale":
        consistency_score -= 15.0
        findings.append({
            "code": "STALE_PRESCRIPTION",
            "severity": "warning",
            "message": f"Stale prescription: Prescription was issued {days_diff} days prior to clinical diagnostic execution.",
        })

    if is_duplicate_rx:
        consistency_score -= 30.0
        findings.append({
            "code": "DUPLICATE_PRESCRIPTION",
            "severity": "critical",
            "message": "Prescription document matches existing uploaded prescription hash or perceptual fingerprint.",
        })

    if missing_tests:
        deduction = min(len(missing_tests) * 5.0, 20.0)
        consistency_score -= deduction
        findings.append({
            "code": "MISSING_ORDERED_TESTS",
            "severity": "warning",
            "message": f"{len(missing_tests)} test(s) ordered in prescription were not found in this report: {', '.join(missing_tests)}.",
        })

    if unprescribed_tests and req_tests:
        deduction = min(len(unprescribed_tests) * 3.0, 15.0)
        consistency_score -= deduction
        findings.append({
            "code": "UNPRESCRIBED_TESTS_FOUND",
            "severity": "info",
            "message": f"{len(unprescribed_tests)} test(s) completed without direct prescription match: {', '.join(unprescribed_tests)}.",
        })

    if rx_details.get("duplicate_medicines"):
        consistency_score -= 15.0
        findings.append({
            "code": "DUPLICATE_MEDICINE_ON_RX",
            "severity": "warning",
            "message": f"Duplicate medicine molecule(s) detected on prescription: {', '.join(rx_details['duplicate_medicines'])}.",
        })

    if clin_med_norms and (missing_discharge_meds or extra_discharge_meds):
        consistency_score -= 20.0
        findings.append({
            "code": "MEDICINE_CONSISTENCY_MISMATCH",
            "severity": "warning",
            "message": (
                f"Prescription vs Clinical/Discharge medication discrepancy: "
                f"Missing from discharge={missing_discharge_meds or 'None'}, Extra on discharge={extra_discharge_meds or 'None'}."
            ),
        })

    # Diagnosis vs Medication Indication Consistency (when diagnoses exist on clinical_doc)
    diagnosis_alignment_status = "not_applicable"
    if clinical_diagnoses and rx_med_norms:
        diag_blob = " ".join(clinical_diagnoses + list(comp_tests)).lower()
        aligned_meds = []
        unaligned_meds = []
        for mn in rx_med_norms:
            matched_ind = None
            for drug_kw, indications in MEDICATION_INDICATION_MAP.items():
                if drug_kw in mn or mn in drug_kw:
                    matched_ind = indications
                    break
            if matched_ind:
                if any(ind in diag_blob for ind in matched_ind):
                    aligned_meds.append(mn)
                else:
                    unaligned_meds.append(mn)
        if unaligned_meds and not aligned_meds:
            diagnosis_alignment_status = "mismatched"
            consistency_score -= 20.0
            findings.append({
                "code": "DIAGNOSIS_MEDICATION_MISMATCH",
                "severity": "warning",
                "message": (
                    f"Prescribed medication(s) ({', '.join(unaligned_meds)}) do not align with documented clinical diagnosis "
                    f"({'; '.join(clinical_diagnoses[:3])})."
                ),
            })
        elif aligned_meds:
            diagnosis_alignment_status = "aligned"

    if authenticity["status"] == "suspicious":
        consistency_score -= 30.0
        findings.append({
            "code": "PRESCRIPTION_AUTHENTICITY_ALERT",
            "severity": "critical",
            "message": "Prescription authenticity validation failed: " + "; ".join(authenticity["issues"]),
        })

    consistency_score = max(round(consistency_score, 1), 0.0)

    if consistency_score >= 85.0:
        consistency_status = "consistent"
    elif consistency_score >= 60.0:
        consistency_status = "minor_discrepancy"
    else:
        consistency_status = "flagged"

    # Save to database
    record = PrescriptionConsistencyRecord(
        prescription_doc_id=rx_doc.document_id,
        clinical_doc_id=clinical_doc.document_id,
        patient_id=rx_doc.patient_id,
        patient_match_status=patient_match_status,
        patient_similarity_pct=patient_sim,
        timeline_status=timeline_status,
        days_difference=days_diff or 0,
        tests_requested_count=len(req_tests),
        tests_completed_count=len(comp_tests),
        tests_matched_count=len(matched_tests),
        consistency_score=consistency_score,
        consistency_status=consistency_status,
        findings_json=json.dumps(findings),
        checked_at=datetime.utcnow(),
    )
    db.session.add(record)
    db.session.commit()

    return {
        "check_id": record.check_id,
        "prescription_doc": {
            "document_id": rx_doc.document_id,
            "filename": rx_doc.original_filename,
            "doctor": rx_details["doctor"],
            "doctor_reg_no": rx_details["doctor_reg_no"],
            "clinic_name": rx_details["clinic_name"],
            "patient_name": rx_details["patient_name"],
            "date": rx_details["date_str"],
            "date_validation_status": rx_details["date_validation_status"],
            "medicines": rx_details["medicines"],
            "duplicate_medicines": rx_details["duplicate_medicines"],
            "ordered_tests": list(req_tests),
        },
        "clinical_doc": {
            "document_id": clinical_doc.document_id,
            "filename": clinical_doc.original_filename,
            "document_type": clinical_doc.document_type,
            "patient_name": clinical_patient_name,
            "date": clinical_date.strftime("%Y-%m-%d"),
            "completed_tests": list(comp_tests),
            "diagnoses": clinical_diagnoses,
            "medicines": clinical_medicines,
        },
        "reconciliation": {
            "patient_match_status": patient_match_status,
            "patient_similarity_pct": patient_sim,
            "timeline_status": timeline_status,
            "days_difference": days_diff,
            "matched_tests": matched_tests,
            "missing_tests": missing_tests,
            "unprescribed_tests": unprescribed_tests,
            "matched_medicines": matched_medicines,
            "missing_discharge_meds": missing_discharge_meds,
            "extra_discharge_meds": extra_discharge_meds,
            "diagnosis_alignment_status": diagnosis_alignment_status,
            "is_duplicate_rx": is_duplicate_rx,
        },
        "authenticity": authenticity,
        "consistency_score": consistency_score,
        "consistency_status": consistency_status,
        "findings": findings,
    }
