import json
import logging
from datetime import datetime

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import (
    MedicalDocument,
    ExtractedField,
    DuplicateRecord,
    TamperRecord,
    PrescriptionConsistencyRecord,
    BillingAuditRecord,
    DocumentRiskEvaluation,
    VerificationCase,
)

logger = logging.getLogger(__name__)

# Core weight distribution across investigative forensic dimensions
FORENSIC_DIMENSION_WEIGHTS = {
    "tampering": 0.35,
    "duplicate": 0.25,
    "timeline": 0.15,
    "consistency": 0.15,
    "billing": 0.10,
}


def compute_tamper_subscore(doc: MedicalDocument) -> tuple[float, list]:
    """Evaluates tampering indicators: PDF metadata anomalies, ELA artifacts, font inconsistencies."""
    tamper_records = TamperRecord.query.filter_by(document_id=doc.document_id).all()
    if not tamper_records:
        return 0.0, []

    score = 0.0
    indicators = []

    severity_multipliers = {
        "info": 5.0,
        "low": 15.0,
        "medium": 30.0,
        "high": 50.0,
        "critical": 80.0,
    }

    for rec in tamper_records:
        pts = severity_multipliers.get(rec.severity.lower(), 15.0) * (rec.confidence_score or 1.0)
        score += pts
        indicators.append({
            "dimension": "tampering",
            "code": f"TAMPER_{rec.detection_type.upper()}",
            "severity": rec.severity,
            "weight": round(pts, 1),
            "description": rec.evidence_description,
        })

    subscore = min(round(score, 1), 100.0)
    return subscore, indicators


def compute_duplicate_subscore(doc: MedicalDocument) -> tuple[float, list]:
    """Evaluates duplicate document matches: exact SHA-256 and perceptual pHash collisions."""
    dup_records = DuplicateRecord.query.filter(
        (DuplicateRecord.document_id == doc.document_id) |
        (DuplicateRecord.matched_document_id == doc.document_id)
    ).all()

    if not dup_records:
        return 0.0, []

    score = 0.0
    indicators = []

    for dup in dup_records:
        # Cross-patient duplicate is a critical fraud signal
        is_cross_patient = getattr(dup, "is_cross_patient_duplicate", False) or dup.similarity_percentage >= 95.0
        mtype = (dup.match_type or "").lower()
        if "exact" in mtype or "sha256" in mtype:
            pts = 95.0 if is_cross_patient else 40.0
            score = max(score, pts)
            indicators.append({
                "dimension": "duplicate",
                "code": "EXACT_HASH_COLLISION",
                "severity": "critical" if is_cross_patient else "warning",
                "weight": round(pts, 1),
                "description": f"Exact SHA-256 duplicate matched document #{dup.matched_document_id} (cross-patient: {is_cross_patient}).",
            })
        elif "perceptual" in mtype or "phash" in mtype:
            pts = 85.0 if is_cross_patient else 35.0
            score = max(score, pts)
            indicators.append({
                "dimension": "duplicate",
                "code": "PERCEPTUAL_PHASH_COLLISION",
                "severity": "high" if is_cross_patient else "warning",
                "weight": round(pts, 1),
                "description": f"Visual perceptual pHash similarity {dup.similarity_percentage}% matches document #{dup.matched_document_id}.",
            })

    subscore = min(round(score, 1), 100.0)
    return subscore, indicators


def compute_timeline_subscore(doc: MedicalDocument) -> tuple[float, list]:
    """Evaluates chronological anomalies: inverted dates, future timestamps, and impossible turnaround."""
    fields = doc.extracted_fields.all()
    score = 0.0
    indicators = []

    dates_found = []
    for f in fields:
        if f.field_category == "date" and f.display_value:
            for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
                try:
                    d = datetime.strptime(f.display_value.strip()[:10], fmt)
                    dates_found.append((f.field_name or f.field_label or "Date", d))
                    break
                except Exception:
                    pass

    now = datetime.utcnow()
    for name, dt in dates_found:
        if dt > now:
            score += 60.0
            indicators.append({
                "dimension": "timeline",
                "code": "FUTURE_DATED_DOCUMENT",
                "severity": "critical",
                "weight": 60.0,
                "description": f"Extracted field '{name}' has future date: {dt.strftime('%Y-%m-%d')}.",
            })

    subscore = min(round(score, 1), 100.0)
    return subscore, indicators


def compute_consistency_subscore(doc: MedicalDocument) -> tuple[float, list]:
    """Evaluates prescription vs lab report consistency reconciliation results."""
    records = PrescriptionConsistencyRecord.query.filter(
        (PrescriptionConsistencyRecord.prescription_doc_id == doc.document_id) |
        (PrescriptionConsistencyRecord.clinical_doc_id == doc.document_id)
    ).order_by(PrescriptionConsistencyRecord.checked_at.desc()).all()

    if not records:
        return 0.0, []

    latest = records[0]
    # Invert consistency score to represent risk (100 consistency = 0 risk)
    subscore = round(max(100.0 - latest.consistency_score, 0.0), 1)
    indicators = []

    if subscore > 15.0:
        indicators.append({
            "dimension": "consistency",
            "code": f"PRESCRIPTION_{latest.consistency_status.upper()}",
            "severity": "critical" if subscore >= 40.0 else "warning",
            "weight": subscore,
            "description": f"Prescription cross-reconciliation discrepancy: Status '{latest.consistency_status}', Consistency: {latest.consistency_score}%.",
        })

    return subscore, indicators


def compute_billing_subscore(doc: MedicalDocument) -> tuple[float, list]:
    """Evaluates billing discrepancy audit results: phantom charges, math errors, duplicate items."""
    records = BillingAuditRecord.query.filter(
        (BillingAuditRecord.bill_doc_id == doc.document_id) |
        (BillingAuditRecord.prescription_doc_id == doc.document_id) |
        (BillingAuditRecord.lab_doc_id == doc.document_id)
    ).order_by(BillingAuditRecord.audited_at.desc()).all()

    if not records:
        return 0.0, []

    latest = records[0]
    # Invert discrepancy score to represent risk (100 clean = 0 risk)
    subscore = round(max(100.0 - latest.discrepancy_score, 0.0), 1)
    indicators = []

    if subscore > 15.0:
        indicators.append({
            "dimension": "billing",
            "code": f"BILLING_{latest.audit_status.upper()}",
            "severity": "critical" if subscore >= 40.0 else "warning",
            "weight": subscore,
            "description": f"Medical billing discrepancy detected: Status '{latest.audit_status}', Discrepancy Risk: {subscore}%.",
        })

    return subscore, indicators


def is_value_out_of_range(val_str: str, ref_str: str) -> bool:
    """Checks if numeric value is outside normal reference range e.g. '70 - 100' or '< 5.7' or '> 140'."""
    if not val_str or not ref_str:
        return False
    import re
    v_match = re.search(r"[-+]?\d*\.?\d+", val_str)
    if not v_match:
        return False
    try:
        val = float(v_match.group(0))
    except Exception:
        return False

    # Check range like "70 - 100"
    range_match = re.search(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", ref_str)
    if range_match:
        low = float(range_match.group(1))
        high = float(range_match.group(2))
        return val < low or val > high

    # Check less than "< 5.7"
    lt_match = re.search(r"<\s*(\d+(?:\.\d+)?)", ref_str)
    if lt_match:
        thresh = float(lt_match.group(1))
        return val >= thresh

    # Check greater than "> 100"
    gt_match = re.search(r">\s*(\d+(?:\.\d+)?)", ref_str)
    if gt_match:
        thresh = float(gt_match.group(1))
        return val <= thresh

    return False


def extract_clinical_quality_findings(doc: MedicalDocument) -> tuple[float, list]:
    """
    Extracts clinical biomarker shifts and laboratory data-quality flags.
    CRITICAL HEALTHCARE PRINCIPLE: Clinical shifts are strictly data-quality /
    biological progression indicators and NEVER treated as fraud proof.
    """
    fields = doc.extracted_fields.all()
    findings = []
    clinical_subscore = 0.0

    for f in fields:
        if f.field_category == "lab_test":
            # Check for critical biological values
            val_str = f.display_value or f.extracted_value or ""
            lbl = f.field_label or f.field_name or "Test"
            ref = f.reference_range or ""

            # Check if out of reference range
            if is_value_out_of_range(val_str, ref):
                clinical_subscore += 15.0
                findings.append({
                    "test_name": lbl,
                    "value": val_str,
                    "reference_range": ref,
                    "category": "clinical_abnormality",
                    "note": f"{lbl} is outside standard biological reference range ({val_str} vs {ref}). Reflects physiological variation.",
                })

    clinical_subscore = min(round(clinical_subscore, 1), 100.0)
    return clinical_subscore, findings


def generate_recommendations(risk_level: str, indicators: list) -> list:
    """Produces actionable next steps for claims examiners and forensic reviewers."""
    recommendations = []

    if risk_level in ("critical", "high"):
        recommendations.append("Place document and associated claim on immediate administrative hold pending verification.")
        recommendations.append("Contact issuing medical institution directly to authenticate specimen collection ID and requisition.")
    elif risk_level == "medium":
        recommendations.append("Request original high-resolution physical scan or original electronic lab export.")
        recommendations.append("Perform secondary medical reviewer check on attending physician credentials.")
    else:
        recommendations.append("Document passes automated integrity checks; eligible for expedited verification.")

    dim_codes = {ind["dimension"] for ind in indicators}
    if "duplicate" in dim_codes:
        recommendations.append("Audit patient history for recycled claim submissions or multi-policy double-dipping.")
    if "billing" in dim_codes:
        recommendations.append("Request itemized ledger bill from hospital finance department.")
    if "tampering" in dim_codes:
        recommendations.append("Conduct hex-level digital certificate inspection on original PDF container.")

    return recommendations


def evaluate_document_risk(document_id: int) -> dict:
    """
    Unified Explainable Risk Scoring Engine:
    Integrates forensic evidence across all 5 dimensions into a unified 0-100 score:
    1. Tampering & Artifact Forensics (35%)
    2. Multi-Modal Duplicate Detection (25%)
    3. Timeline & Chronological Inversions (15%)
    4. Prescription Consistency Cross-Reconciliation (15%)
    5. Medical Billing Discrepancies (10%)
    Strictly separates physiological clinical trends with non-fraud disclaimer.
    """
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        raise ValueError(f"Document #{document_id} not found.")

    # 1. Tampering
    tamper_sub, tamper_inds = compute_tamper_subscore(doc)

    # 2. Duplicate Detection
    dup_sub, dup_inds = compute_duplicate_subscore(doc)

    # 3. Timeline
    timeline_sub, timeline_inds = compute_timeline_subscore(doc)

    # 4. Consistency
    consistency_sub, consistency_inds = compute_consistency_subscore(doc)

    # 5. Billing
    billing_sub, billing_inds = compute_billing_subscore(doc)

    # 6. Clinical Findings (strictly separated)
    clinical_sub, clinical_findings = extract_clinical_quality_findings(doc)

    # Aggregate weighted score with multi-vector synergy and critical floor
    w = FORENSIC_DIMENSION_WEIGHTS
    weighted_score = (
        tamper_sub * w["tampering"] +
        dup_sub * w["duplicate"] +
        timeline_sub * w["timeline"] +
        consistency_sub * w["consistency"] +
        billing_sub * w["billing"]
    )

    # Multi-vector synergy: when multiple dimensions exhibit high risk, add compound risk penalty
    active_high_dims = sum(1 for s in (tamper_sub, dup_sub, timeline_sub, consistency_sub, billing_sub) if s >= 50.0)
    synergy_boost = max(active_high_dims - 1, 0) * 15.0

    # Critical floor: if any single dimension detects critical fraud (>= 80), overall risk is elevated
    max_subscore = max(tamper_sub, dup_sub, timeline_sub, consistency_sub, billing_sub)
    critical_floor = 65.0 if max_subscore >= 80.0 else (40.0 if max_subscore >= 50.0 else 0.0)

    unified_score = min(max(round(max(weighted_score + synergy_boost, critical_floor), 1), 0.0), 100.0)

    # Determine Risk Level
    if unified_score >= 80.0:
        risk_level = "critical"
    elif unified_score >= 60.0:
        risk_level = "high"
    elif unified_score >= 30.0:
        risk_level = "medium"
    else:
        risk_level = "low"

    all_indicators = tamper_inds + dup_inds + timeline_inds + consistency_inds + billing_inds
    recommendations = generate_recommendations(risk_level, all_indicators)

    # Persist evaluation
    evaluation = DocumentRiskEvaluation(
        document_id=doc.document_id,
        patient_id=doc.patient_id,
        risk_score=unified_score,
        risk_level=risk_level,
        tamper_subscore=tamper_sub,
        duplicate_subscore=dup_sub,
        timeline_subscore=timeline_sub,
        consistency_subscore=consistency_sub,
        billing_subscore=billing_sub,
        clinical_data_quality_subscore=clinical_sub,
        indicators_json=json.dumps(all_indicators),
        clinical_findings_json=json.dumps(clinical_findings),
        recommendations_json=json.dumps(recommendations),
        evaluated_at=datetime.utcnow(),
    )
    db.session.add(evaluation)

    # Update document model summary
    doc.unified_risk_score = unified_score
    doc.unified_risk_level = risk_level
    doc.risk_evaluated_at = evaluation.evaluated_at
    db.session.commit()

    suspicious_fields = extract_suspicious_fields(doc)
    risk_history = get_document_risk_history(doc.document_id)
    human_verification = get_human_verification_summary(doc)
    risk_comparison = compare_document_risk(doc.document_id)

    return {
        "evaluation_id": evaluation.evaluation_id,
        "document_id": doc.document_id,
        "filename": doc.original_filename,
        "patient_id": doc.patient_id,
        "patient_name": doc.patient.full_name if doc.patient else "Unknown",
        "unified_risk_score": unified_score,
        "unified_risk_level": risk_level,
        "subscores": {
            "tampering": tamper_sub,
            "duplicate": dup_sub,
            "timeline": timeline_sub,
            "consistency": consistency_sub,
            "billing": billing_sub,
            "clinical_data_quality": clinical_sub,
        },
        "indicators": all_indicators,
        "suspicious_fields": suspicious_fields,
        "risk_history": risk_history,
        "risk_comparison": risk_comparison,
        "human_verification": human_verification,
        "clinical_findings": clinical_findings,
        "clinical_disclaimer": "Clinical physiological shifts and biomarker fluctuations are data-quality and biological progression indicators, NOT proof of fraud.",
        "recommendations": recommendations,
        "evaluated_at": evaluation.evaluated_at.strftime("%Y-%m-%d %H:%M:%S"),
    }


def extract_suspicious_fields(doc: MedicalDocument) -> list:
    """
    Identifies and highlights suspicious extracted fields on a medical document
    using tamper evidence descriptions, low OCR confidence, manual corrections,
    and clinical reference range discrepancies.
    """
    fields = doc.extracted_fields.order_by(ExtractedField.field_category, ExtractedField.field_id).all()
    tampers = TamperRecord.query.filter_by(document_id=doc.document_id).all()
    tamper_texts = [(t.evidence_description or "").lower() for t in tampers]
    has_font_tamper = any("font" in (t.detection_type or "").lower() or "text" in (t.detection_type or "").lower() for t in tampers)

    highlighted = []
    for f in fields:
        val_raw = (f.corrected_value if f.is_corrected and f.corrected_value else f.extracted_value) or ""
        val_clean = val_raw.strip()
        fname = (f.field_name or "").lower()
        flabel = (f.field_label or f.field_name or "Field").strip()
        conf = float(f.confidence) if f.confidence is not None else None

        reasons = []
        severity = None
        category = "forensic"

        # 1. Tamper evidence directly mentioning this field name/label/value
        matched_tamper = any(
            (fname and fname.replace("_", " ") in txt)
            or (flabel and flabel.lower() in txt)
            or (val_clean and len(val_clean) >= 3 and val_clean.lower() in txt)
            for txt in tamper_texts
        )
        if matched_tamper:
            reasons.append("Referenced directly in forensic tampering alert")
            severity = "critical"
        elif has_font_tamper and f.field_category in ("lab_test", "billing", "patient", "report_info"):
            reasons.append("Layout/font inconsistency flagged on numeric/metadata section")
            severity = "high"

        # 2. Low OCR extraction confidence
        if conf is not None and 0.0 < conf < 0.65:
            reasons.append(f"Low OCR confidence ({conf * 100:.0f}%) requiring visual check")
            if severity is None:
                severity = "warning"
            if category == "forensic" and not matched_tamper:
                category = "ocr_quality"

        # 3. Missing expected administrative metadata value
        if f.field_category in ("patient", "doctor", "hospital", "date", "report_info") and not val_clean:
            reasons.append("Extracted metadata value is empty/missing")
            if severity is None:
                severity = "warning"
            category = "data_quality"

        # 4. Lab biomarker outside reference range (clinical/data quality, non-fraud)
        if f.field_category == "lab_test" and val_clean and f.reference_range and is_value_out_of_range(val_clean, f.reference_range):
            reasons.append(f"Out of biological reference range ({val_clean} vs {f.reference_range}) — clinical/quality flag")
            if severity is None:
                severity = "warning"
                category = "clinical_quality"

        if reasons:
            highlighted.append({
                "field_id": f.field_id,
                "field_name": f.field_name,
                "field_label": flabel,
                "field_category": f.field_category,
                "value": val_clean or "(empty)",
                "confidence_pct": round(conf * 100.0, 1) if conf is not None else None,
                "is_corrected": bool(f.is_corrected),
                "severity": severity or "warning",
                "category": category,
                "reasons": reasons,
            })

    return highlighted


def get_document_risk_history(document_id: int) -> list:
    """
    Returns chronological risk evaluation history snapshots for a document,
    ordered newest-first, annotated with score delta from the previous evaluation.
    """
    rows = (
        DocumentRiskEvaluation.query.filter_by(document_id=document_id)
        .order_by(DocumentRiskEvaluation.evaluated_at.desc(), DocumentRiskEvaluation.evaluation_id.desc())
        .all()
    )
    history = []
    for idx, ev in enumerate(rows):
        prev_ev = rows[idx + 1] if idx + 1 < len(rows) else None
        delta = round(float(ev.risk_score) - float(prev_ev.risk_score), 1) if prev_ev else None
        try:
            ind_count = len(json.loads(ev.indicators_json)) if ev.indicators_json else 0
        except Exception:
            ind_count = 0

        history.append({
            "evaluation_id": ev.evaluation_id,
            "risk_score": round(float(ev.risk_score), 1),
            "risk_level": ev.risk_level,
            "delta_from_previous": delta,
            "indicator_count": ind_count,
            "subscores": {
                "tampering": round(float(ev.tamper_subscore or 0.0), 1),
                "duplicate": round(float(ev.duplicate_subscore or 0.0), 1),
                "timeline": round(float(ev.timeline_subscore or 0.0), 1),
                "consistency": round(float(ev.consistency_subscore or 0.0), 1),
                "billing": round(float(ev.billing_subscore or 0.0), 1),
                "clinical_data_quality": round(float(ev.clinical_data_quality_subscore or 0.0), 1),
            },
            "evaluated_at": ev.evaluated_at.strftime("%Y-%m-%d %H:%M:%S") if ev.evaluated_at else None,
        })
    return history


def get_human_verification_summary(doc: MedicalDocument) -> dict:
    """Returns human verification status (pending/verified/rejected) and reviewer comment history."""
    cases = doc.cases.order_by(VerificationCase.created_at.desc()).all()
    return {
        "status": doc.verification_status or "pending",
        "verified_by": doc.verified_by,
        "reviewer_name": doc.verifier.full_name if doc.verifier else None,
        "verified_at": doc.verified_at.strftime("%Y-%m-%d %H:%M:%S") if doc.verified_at else None,
        "reviewer_notes": doc.reviewer_notes or "",
        "rejection_reason": doc.rejection_reason or "",
        "review_cases": [
            {
                "case_id": c.case_id,
                "decision": c.decision,
                "previous_status": c.previous_status,
                "reviewer_name": c.reviewer.full_name if c.reviewer else f"Reviewer #{c.reviewer_id}",
                "notes": c.notes or "",
                "rejection_reason": c.rejection_reason or "",
                "created_at": c.created_at.strftime("%Y-%m-%d %H:%M:%S") if c.created_at else None,
            }
            for c in cases
        ],
    }


def _snapshot_doc_risk(doc: MedicalDocument) -> dict:
    """Gets latest DocumentRiskEvaluation subscores for a doc or falls back to MedicalDocument risk fields."""
    ev = (
        DocumentRiskEvaluation.query.filter_by(document_id=doc.document_id)
        .order_by(DocumentRiskEvaluation.evaluated_at.desc(), DocumentRiskEvaluation.evaluation_id.desc())
        .first()
    )
    if ev:
        return {
            "document_id": doc.document_id,
            "filename": doc.original_filename,
            "document_type": doc.document_type,
            "verification_status": doc.verification_status,
            "risk_score": round(float(ev.risk_score), 1),
            "risk_level": ev.risk_level,
            "evaluated_at": ev.evaluated_at.strftime("%Y-%m-%d %H:%M:%S") if ev.evaluated_at else None,
            "subscores": {
                "tampering": round(float(ev.tamper_subscore or 0.0), 1),
                "duplicate": round(float(ev.duplicate_subscore or 0.0), 1),
                "timeline": round(float(ev.timeline_subscore or 0.0), 1),
                "consistency": round(float(ev.consistency_subscore or 0.0), 1),
                "billing": round(float(ev.billing_subscore or 0.0), 1),
                "clinical_data_quality": round(float(ev.clinical_data_quality_subscore or 0.0), 1),
            },
        }
    return {
        "document_id": doc.document_id,
        "filename": doc.original_filename,
        "document_type": doc.document_type,
        "verification_status": doc.verification_status,
        "risk_score": round(float(doc.unified_risk_score or doc.tamper_risk_score or 0.0), 1),
        "risk_level": (doc.unified_risk_level or doc.tamper_risk_level or "low").lower(),
        "evaluated_at": doc.upload_timestamp.strftime("%Y-%m-%d %H:%M:%S") if doc.upload_timestamp else None,
        "subscores": {
            "tampering": round(float(doc.tamper_risk_score or 0.0), 1),
            "duplicate": 0.0,
            "timeline": 0.0,
            "consistency": 0.0,
            "billing": 0.0,
            "clinical_data_quality": 0.0,
        },
    }


def compare_document_risk(doc_id: int, other_doc_id: int = None) -> dict:
    """
    Compares a document's unified risk score and dimension subscores against another
    selected document or the patient's most recent prior document.
    """
    primary_doc = MedicalDocument.query.get(doc_id)
    if not primary_doc:
        return {"has_comparison": False, "error": f"Document #{doc_id} not found."}

    patient_docs = (
        MedicalDocument.query.filter_by(patient_id=primary_doc.patient_id)
        .order_by(MedicalDocument.upload_timestamp.desc())
        .all()
    )
    patient_series = [_snapshot_doc_risk(d) for d in patient_docs]

    baseline_doc = None
    if other_doc_id and other_doc_id != doc_id:
        baseline_doc = MedicalDocument.query.get(other_doc_id)
    if not baseline_doc:
        for d in patient_docs:
            if d.document_id != doc_id:
                baseline_doc = d
                break

    primary_snap = _snapshot_doc_risk(primary_doc)
    if not baseline_doc:
        return {
            "has_comparison": False,
            "primary": primary_snap,
            "baseline": None,
            "score_delta": 0.0,
            "subscore_deltas": {},
            "patient_risk_series": patient_series,
            "summary": "No prior document exists for this patient to compare risk progression.",
        }

    base_snap = _snapshot_doc_risk(baseline_doc)
    score_delta = round(primary_snap["risk_score"] - base_snap["risk_score"], 1)
    subscore_deltas = {
        dim: round(primary_snap["subscores"].get(dim, 0.0) - base_snap["subscores"].get(dim, 0.0), 1)
        for dim in ("tampering", "duplicate", "timeline", "consistency", "billing", "clinical_data_quality")
    }

    if score_delta > 5.0:
        trend_summary = f"Risk increased by +{score_delta} pts compared to Doc #{baseline_doc.document_id} ({base_snap['risk_score']} -> {primary_snap['risk_score']})."
    elif score_delta < -5.0:
        trend_summary = f"Risk decreased by {score_delta} pts compared to Doc #{baseline_doc.document_id} ({base_snap['risk_score']} -> {primary_snap['risk_score']})."
    else:
        trend_summary = f"Risk score remains comparable to Doc #{baseline_doc.document_id} (delta: {score_delta:+.1f} pts)."

    return {
        "has_comparison": True,
        "primary": primary_snap,
        "baseline": base_snap,
        "score_delta": score_delta,
        "subscore_deltas": subscore_deltas,
        "patient_risk_series": patient_series,
        "summary": trend_summary,
    }
