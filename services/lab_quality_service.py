import re
from datetime import datetime
from core.extensions import db
from models.document import MedicalDocument, ExtractedField, TamperRecord
from models.lab_quality import LabFacility, LabDeltaCheckLog
from services.prescription_service import resolve_canonical_test_name

# Clinical Delta Check Reference Parameters (Standard Clinical Pathology Protocol)
# Format: {canonical_key: {"max_delta_pct": float, "window_hours": int, "critical_threshold_pct": float}}
DELTA_CHECK_STANDARDS = {
    "potassium": {"max_delta_pct": 30.0, "window_hours": 48, "critical_threshold_pct": 50.0},
    "sodium": {"max_delta_pct": 10.0, "window_hours": 48, "critical_threshold_pct": 18.0},
    "hemoglobin": {"max_delta_pct": 25.0, "window_hours": 72, "critical_threshold_pct": 45.0},
    "creatinine": {"max_delta_pct": 50.0, "window_hours": 48, "critical_threshold_pct": 100.0},
    "platelets": {"max_delta_pct": 50.0, "window_hours": 48, "critical_threshold_pct": 80.0},
    "bilirubin": {"max_delta_pct": 50.0, "window_hours": 48, "critical_threshold_pct": 100.0},
    "fasting_glucose": {"max_delta_pct": 60.0, "window_hours": 24, "critical_threshold_pct": 100.0},
    "wbc": {"max_delta_pct": 60.0, "window_hours": 48, "critical_threshold_pct": 120.0},
}


def _extract_numeric_val(val_str: str) -> float | None:
    if not val_str:
        return None
    m = re.search(r"[-+]?\d*\.?\d+", str(val_str).replace(",", ""))
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def get_or_create_facility(
    facility_name: str,
    city: str = None,
    state: str = None,
    license_num: str = None
) -> LabFacility:
    """
    Finds or provisions a diagnostic laboratory facility profile.
    """
    clean_name = (facility_name or "MediTrust Diagnostic Network").strip()
    fac = LabFacility.query.filter(LabFacility.name.ilike(clean_name)).first()
    if not fac:
        fac = LabFacility(
            name=clean_name,
            license_number=license_num or f"LIC-{abs(hash(clean_name)) % 100000:05d}",
            accreditation_status="NABL_ACCREDITED",
            city=city or "Pune",
            state=state or "Maharashtra",
            quality_score=95.0,
            total_reports_processed=0,
            total_flags_count=0,
            is_trusted=True,
            created_at=datetime.utcnow(),
        )
        db.session.add(fac)
        db.session.commit()
    return fac


def perform_delta_checks(current_doc_id: int) -> dict:
    """
    Performs clinical delta checks comparing the current document's lab biomarkers
    against the patient's previous historical report within the relevant temporal window.
    """
    current_doc = MedicalDocument.query.get(current_doc_id)
    if not current_doc:
        raise ValueError(f"Document #{current_doc_id} not found.")

    # Find patient's earlier documents
    prev_doc = (
        MedicalDocument.query.filter(
            MedicalDocument.patient_id == current_doc.patient_id,
            MedicalDocument.document_id != current_doc.document_id,
            MedicalDocument.upload_timestamp <= current_doc.upload_timestamp,
        )
        .order_by(MedicalDocument.upload_timestamp.desc())
        .first()
    )

    current_fields = ExtractedField.query.filter_by(document_id=current_doc.document_id).all()
    if not current_fields or not prev_doc:
        return {
            "document_id": current_doc_id,
            "patient_id": current_doc.patient_id,
            "previous_document_id": prev_doc.document_id if prev_doc else None,
            "has_historical_baseline": bool(prev_doc),
            "delta_checks": [],
            "violation_count": 0,
            "critical_violations": 0,
            "summary": "No baseline document available for longitudinal delta check." if not prev_doc else "No biomarkers extracted.",
        }

    prev_fields = ExtractedField.query.filter_by(document_id=prev_doc.document_id).all()

    # Index previous fields by canonical test name
    prev_map = {}
    for pf in prev_fields:
        c_name = resolve_canonical_test_name(pf)
        val = _extract_numeric_val(pf.display_value)
        if c_name and val is not None:
            prev_map[c_name] = (val, pf)

    # Time elapsed between reports
    time_diff = current_doc.upload_timestamp - prev_doc.upload_timestamp
    hours_elapsed = max(time_diff.total_seconds() / 3600.0, 0.1)

    delta_results = []
    violation_count = 0
    critical_count = 0

    for cf in current_fields:
        c_name = resolve_canonical_test_name(cf)
        cur_val = _extract_numeric_val(cf.display_value)

        if not c_name or cur_val is None or c_name not in prev_map:
            continue

        prev_val, pf = prev_map[c_name]
        if prev_val == 0:
            continue

        delta_pct = ((cur_val - prev_val) / prev_val) * 100.0
        abs_delta_pct = abs(delta_pct)

        # Lookup delta check standards
        std = None
        for std_key, std_cfg in DELTA_CHECK_STANDARDS.items():
            if std_key in c_name.lower():
                std = std_cfg
                break

        if not std:
            std = {"max_delta_pct": 50.0, "window_hours": 48, "critical_threshold_pct": 80.0}

        is_violation = False
        severity = "normal"
        clinical_note = "Within expected biological variation."

        # Check if shift occurred within the time window
        if hours_elapsed <= std["window_hours"]:
            if abs_delta_pct >= std["critical_threshold_pct"]:
                is_violation = True
                severity = "critical"
                clinical_note = f"Acute physiological shift: {abs_delta_pct:.1f}% deviation in {hours_elapsed:.1f}h exceeds critical ceiling ({std['critical_threshold_pct']}%). Potential pre-analytical error or calibration drift."
                critical_count += 1
                violation_count += 1
            elif abs_delta_pct >= std["max_delta_pct"]:
                is_violation = True
                severity = "warning"
                clinical_note = f"Delta check warning: {abs_delta_pct:.1f}% deviation in {hours_elapsed:.1f}h exceeds threshold ({std['max_delta_pct']}%)."
                violation_count += 1

        # Record in DB
        check_log = LabDeltaCheckLog(
            patient_id=current_doc.patient_id,
            current_document_id=current_doc.document_id,
            previous_document_id=prev_doc.document_id,
            biomarker_name=cf.field_label or cf.field_name or c_name,
            current_value=cur_val,
            previous_value=prev_val,
            unit=cf.unit or pf.unit or "-",
            hours_elapsed=hours_elapsed,
            delta_percentage=delta_pct,
            is_delta_violation=is_violation,
            violation_severity=severity,
            clinical_note=clinical_note,
            created_at=datetime.utcnow(),
        )
        db.session.add(check_log)

        delta_results.append({
            "biomarker": cf.field_label or cf.field_name or c_name,
            "current_value": cur_val,
            "previous_value": prev_val,
            "unit": cf.unit or pf.unit or "-",
            "delta_percentage": round(delta_pct, 1),
            "hours_elapsed": round(hours_elapsed, 1),
            "is_violation": is_violation,
            "severity": severity,
            "note": clinical_note,
        })

    db.session.commit()

    return {
        "document_id": current_doc_id,
        "patient_id": current_doc.patient_id,
        "previous_document_id": prev_doc.document_id,
        "has_historical_baseline": True,
        "hours_elapsed": round(hours_elapsed, 1),
        "delta_checks": delta_results,
        "violation_count": violation_count,
        "critical_violations": critical_count,
        "summary": f"Evaluated {len(delta_results)} matched biomarkers. {violation_count} delta violation(s) detected.",
    }


def update_lab_quality_metrics(facility_id: int) -> dict:
    """
    Recomputes institutional laboratory quality and reliability score.
    """
    fac = LabFacility.query.get(facility_id)
    if not fac:
        raise ValueError(f"LabFacility #{facility_id} not found.")

    # Find document IDs associated with this facility via ExtractedField
    matching_doc_ids = [
        row[0] for row in db.session.query(ExtractedField.document_id)
        .filter(
            ExtractedField.field_category == "hospital",
            ExtractedField.extracted_value.ilike(f"%{fac.name}%")
        )
        .distinct()
        .all()
    ]

    total_reports = len(matching_doc_ids)

    if total_reports > 0:
        tamper_count = TamperRecord.query.filter(
            TamperRecord.document_id.in_(matching_doc_ids),
            TamperRecord.severity.in_(["high", "critical"])
        ).count()

        delta_violation_count = LabDeltaCheckLog.query.filter(
            LabDeltaCheckLog.current_document_id.in_(matching_doc_ids),
            LabDeltaCheckLog.is_delta_violation.is_(True)
        ).count()
    else:
        tamper_count = 0
        delta_violation_count = 0

    fac.total_reports_processed = total_reports
    fac.total_flags_count = tamper_count + delta_violation_count

    score_penalty = (tamper_count * 15.0) + (delta_violation_count * 5.0)
    calculated_score = max(0.0, min(100.0, round(100.0 - score_penalty, 1)))

    fac.quality_score = calculated_score
    fac.is_trusted = calculated_score >= 60.0 and fac.accreditation_status != "SUSPENDED"

    db.session.commit()

    return {
        "facility_id": fac.facility_id,
        "name": fac.name,
        "accreditation_status": fac.accreditation_status,
        "quality_score": fac.quality_score,
        "is_trusted": fac.is_trusted,
        "total_reports": fac.total_reports_processed,
        "total_flags": fac.total_flags_count,
    }
