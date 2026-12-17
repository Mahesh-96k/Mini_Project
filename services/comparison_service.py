import re
import logging
from datetime import datetime
from core.extensions import db
from models.document import MedicalDocument, ExtractedField, ReportComparisonRecord
from models.patient import Patient
from services.patient_service import normalize_test_name, extract_numeric_value

logger = logging.getLogger(__name__)


def compare_medical_reports(base_doc_id: int, target_doc_id: int):
    """
    Performs side-by-side longitudinal comparison between two medical documents:
    - Compares metadata (dates, facilities, doctors, verification statuses, tamper risk scores).
    - Matches and contrasts clinical biomarkers (Glucose, Hb, Cholesterol, RBC, WBC, Platelets, etc.).
    - Evaluates absolute change, percentage change, and physiological directional trend.
    - Detects unit mismatches (e.g. mg/dL vs mmol/L) and reference range variations.
    - Highlights tests unique to each document.
    """
    base_doc = MedicalDocument.query.get(base_doc_id)
    if not base_doc:
        raise ValueError(f"Baseline Document #{base_doc_id} not found.")

    target_doc = MedicalDocument.query.get(target_doc_id)
    if not target_doc:
        raise ValueError(f"Follow-up Document #{target_doc_id} not found.")

    # Chronological ordering hint: ensure base is the earlier report if timestamps differ
    is_swapped = False
    if base_doc.upload_timestamp and target_doc.upload_timestamp:
        if base_doc.upload_timestamp > target_doc.upload_timestamp:
            base_doc, target_doc = target_doc, base_doc
            is_swapped = True

    # Compute time difference
    days_elapsed = None
    if base_doc.upload_timestamp and target_doc.upload_timestamp:
        days_elapsed = abs((target_doc.upload_timestamp - base_doc.upload_timestamp).days)

    # Extract all fields for base doc
    base_fields = base_doc.extracted_fields.all()
    target_fields = target_doc.extracted_fields.all()

    def get_first_meta(fields, cat):
        for f in fields:
            if f.field_category == cat and f.display_value:
                return f.display_value
        return "N/A"

    base_doctor = get_first_meta(base_fields, "doctor")
    target_doctor = get_first_meta(target_fields, "doctor")
    base_hospital = get_first_meta(base_fields, "hospital")
    target_hospital = get_first_meta(target_fields, "hospital")

    # Group lab tests
    base_labs = {
        normalize_test_name(f.field_label or f.field_name): f
        for f in base_fields if f.field_category == "lab_test"
    }
    target_labs = {
        normalize_test_name(f.field_label or f.field_name): f
        for f in target_fields if f.field_category == "lab_test"
    }

    all_test_names = set(base_labs.keys()).union(set(target_labs.keys()))

    matched_tests = []
    base_only_tests = []
    target_only_tests = []

    significant_changes = 0
    unit_mismatches = 0
    range_mismatches = 0

    for test_name in sorted(all_test_names):
        in_base = test_name in base_labs
        in_target = test_name in target_labs

        if in_base and in_target:
            b_field = base_labs[test_name]
            t_field = target_labs[test_name]

            b_raw = b_field.display_value
            t_raw = t_field.display_value

            b_num = extract_numeric_value(b_raw)
            t_num = extract_numeric_value(t_raw)

            b_unit = (b_field.unit or "").strip()
            t_unit = (t_field.unit or "").strip()

            b_range = (b_field.reference_range or "").strip()
            t_range = (t_field.reference_range or "").strip()

            # Unit mismatch check
            unit_diff = bool(b_unit and t_unit and b_unit.lower() != t_unit.lower())
            if unit_diff:
                unit_mismatches += 1

            # Reference range check
            range_diff = bool(b_range and t_range and b_range.lower() != t_range.lower())
            if range_diff:
                range_mismatches += 1

            abs_change = None
            pct_change = None
            trend = "stable"
            severity = "normal"

            if b_num is not None and t_num is not None:
                abs_change = round(t_num - b_num, 2)
                if b_num != 0:
                    pct_change = round(((t_num - b_num) / abs(b_num)) * 100, 1)
                else:
                    pct_change = 0.0

                if abs_change > 0.001:
                    trend = "increased"
                elif abs_change < -0.001:
                    trend = "decreased"
                else:
                    trend = "stable"

                # Check clinical divergence magnitude
                abs_pct = abs(pct_change)
                if abs_pct >= 50.0:
                    severity = "critical"
                    significant_changes += 1
                elif abs_pct >= 30.0 or unit_diff or range_diff:
                    severity = "warning"
                    significant_changes += 1
                elif abs_pct > 5.0:
                    severity = "info"
                else:
                    severity = "normal"
            else:
                if b_raw != t_raw:
                    trend = "changed"
                    severity = "info"

            matched_tests.append({
                "test_name": test_name,
                "base_value": b_raw,
                "base_numeric": b_num,
                "base_unit": b_unit,
                "base_range": b_range,
                "target_value": t_raw,
                "target_numeric": t_num,
                "target_unit": t_unit,
                "target_range": t_range,
                "abs_change": abs_change,
                "pct_change": pct_change,
                "trend": trend,
                "unit_mismatch": unit_diff,
                "range_mismatch": range_diff,
                "severity": severity,
            })

        elif in_base:
            b_field = base_labs[test_name]
            base_only_tests.append({
                "test_name": test_name,
                "value": b_field.display_value,
                "unit": b_field.unit or "",
                "range": b_field.reference_range or "",
            })
        else:
            t_field = target_labs[test_name]
            target_only_tests.append({
                "test_name": test_name,
                "value": t_field.display_value,
                "unit": t_field.unit or "",
                "range": t_field.reference_range or "",
            })

    comparison_result = {
        "is_chronologically_swapped": is_swapped,
        "days_elapsed": days_elapsed,
        "base_document": {
            "document_id": base_doc.document_id,
            "filename": base_doc.original_filename,
            "patient_id": base_doc.patient_id,
            "upload_timestamp": base_doc.upload_timestamp.strftime("%Y-%m-%d %H:%M") if base_doc.upload_timestamp else "N/A",
            "document_type": base_doc.document_type,
            "verification_status": base_doc.verification_status or "pending",
            "tamper_risk_level": base_doc.tamper_risk_level or "low",
            "tamper_risk_score": round(base_doc.tamper_risk_score, 1) if base_doc.tamper_risk_score else 0.0,
            "doctor": base_doctor,
            "hospital": base_hospital,
        },
        "target_document": {
            "document_id": target_doc.document_id,
            "filename": target_doc.original_filename,
            "patient_id": target_doc.patient_id,
            "upload_timestamp": target_doc.upload_timestamp.strftime("%Y-%m-%d %H:%M") if target_doc.upload_timestamp else "N/A",
            "document_type": target_doc.document_type,
            "verification_status": target_doc.verification_status or "pending",
            "tamper_risk_level": target_doc.tamper_risk_level or "low",
            "tamper_risk_score": round(target_doc.tamper_risk_score, 1) if target_doc.tamper_risk_score else 0.0,
            "doctor": target_doctor,
            "hospital": target_hospital,
        },
        "matched_tests": matched_tests,
        "base_only_tests": base_only_tests,
        "target_only_tests": target_only_tests,
        "summary": {
            "total_matched": len(matched_tests),
            "significant_changes_count": significant_changes,
            "unit_mismatches_count": unit_mismatches,
            "range_mismatches_count": range_mismatches,
            "base_only_count": len(base_only_tests),
            "target_only_count": len(target_only_tests),
            "same_patient": base_doc.patient_id == target_doc.patient_id,
        },
    }

    return comparison_result


def record_comparison_history(
    patient_id: int,
    base_doc_id: int,
    target_doc_id: int,
    performed_by: int = None,
    summary_text: str = None,
    significant_changes: int = 0,
):
    """
    Saves an auditable comparison run in the report_comparisons table.
    """
    rec = ReportComparisonRecord(
        patient_id=patient_id,
        base_doc_id=base_doc_id,
        target_doc_id=target_doc_id,
        performed_by=performed_by,
        summary_text=summary_text,
        significant_changes_count=significant_changes,
        created_at=datetime.utcnow(),
    )
    db.session.add(rec)
    db.session.commit()
    return rec
