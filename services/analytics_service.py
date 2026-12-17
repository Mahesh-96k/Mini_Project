import io
import csv
import re
import logging
from datetime import datetime, timedelta
from collections import defaultdict
import statistics

from core.extensions import db
from models.document import (
    MedicalDocument,
    ExtractedField,
    FieldCorrectionHistory,
    DuplicateRecord,
    TamperRecord,
    PrescriptionConsistencyRecord,
    BillingAuditRecord,
    DocumentRiskEvaluation,
    VerificationCase,
)
from models.patient import Patient
from services.risk_scoring_engine import is_value_out_of_range

DEFAULT_MIN_SAMPLE_SIZE = 3
NON_FRAUD_INSTITUTION_DISCLAIMER = (
    "Administrative notice: Higher flag counts alone do not establish that an institution is "
    "committing fraud. Institutional analytics prioritize verified records and enforce sufficient "
    "sample size thresholds (>=3 reports) to evaluate workload, turnaround times, and recurring "
    "document quality issues."
)

logger = logging.getLogger(__name__)

_FACILITY_NOISE_PATTERNS = (
    "reduction in",
    "incidence of",
    "complete blood count",
    "laboratory test report",
    "laboratory director",
    "differential count",
    "clinical laboratory & patient medical record",
    "not detected",
    "none",
    "n/a",
)


def _parse_date_bounds(time_range: str, start_date_str: str = None, end_date_str: str = None, now: datetime = None):
    """Parses preset time_range and optional YYYY-MM-DD start/end bounds into (start_dt, end_dt)."""
    now = now or datetime.utcnow()
    start_dt = None
    end_dt = None

    if start_date_str:
        try:
            start_dt = datetime.strptime(start_date_str.strip(), "%Y-%m-%d")
        except ValueError:
            start_dt = None
    if end_date_str:
        try:
            end_dt = datetime.strptime(end_date_str.strip(), "%Y-%m-%d").replace(hour=23, minute=59, second=59, microsecond=999999)
        except ValueError:
            end_dt = None

    if not start_dt and not end_dt:
        if time_range == "today":
            start_dt = datetime(now.year, now.month, now.day)
        elif time_range == "last_7_days":
            start_dt = now - timedelta(days=7)
        elif time_range == "last_30_days":
            start_dt = now - timedelta(days=30)
        elif time_range == "this_year":
            start_dt = datetime(now.year, 1, 1)

    return start_dt, end_dt


def _effective_risk_level_and_score(doc: MedicalDocument):
    """Returns (effective_risk_level, effective_risk_score) reconciling unified and tamper risk fields."""
    u_score = float(doc.unified_risk_score or 0.0)
    t_score = float(doc.tamper_risk_score or 0.0)
    score = max(u_score, t_score)

    if (u_score > 0.0) or (doc.risk_evaluated_at is not None) or (doc.unified_risk_level in ("medium", "high", "critical")):
        level = (doc.unified_risk_level or "low").lower()
    elif (t_score > 0.0) or (doc.tamper_risk_level in ("medium", "high", "critical")):
        level = (doc.tamper_risk_level or "low").lower()
    else:
        level = (doc.unified_risk_level or doc.tamper_risk_level or "low").lower()

    if level not in ("low", "medium", "high", "critical"):
        level = "low"
    return level, round(score, 1)


def _clean_facility_label(raw_val: str):
    """Filters multiline/OCR-noise facility strings and returns a normalized label or None."""
    if not raw_val or not isinstance(raw_val, str):
        return None
    cleaned = re.sub(r"\s+", " ", raw_val.replace("\r", " ").replace("\n", " ")).strip()
    if len(cleaned) < 3 or len(cleaned) > 65:
        return None
    if "\n" in raw_val and len(raw_val) > 55:
        return None
    low = cleaned.lower()
    if any(noise in low for noise in _FACILITY_NOISE_PATTERNS):
        return None
    if sum(ch.isdigit() for ch in cleaned) > len(cleaned) * 0.4:
        return None
    return cleaned


def _aggregate_facility_stats(docs, doc_ids, field_name: str, fallback_label: str) -> dict:
    """Shared aggregator for Hospital-wise and Laboratory-wise document statistics."""
    if not docs:
        return {"labels": [], "counts": [], "flagged_counts": [], "avg_scores": [], "rows": []}

    field_rows = (
        ExtractedField.query.filter(
            ExtractedField.document_id.in_(doc_ids),
            ExtractedField.field_name == field_name,
        ).all()
    )
    doc_to_name = {}
    for f in field_rows:
        candidate = f.corrected_value if (f.is_corrected and f.corrected_value) else f.extracted_value
        cleaned = _clean_facility_label(candidate)
        if cleaned:
            doc_to_name[f.document_id] = cleaned

    grouped = defaultdict(lambda: {"count": 0, "flagged": 0, "score_sum": 0.0})
    for d in docs:
        label = doc_to_name.get(d.document_id, fallback_label)
        lvl, score = _effective_risk_level_and_score(d)
        grouped[label]["count"] += 1
        grouped[label]["score_sum"] += score
        if lvl in ("medium", "high", "critical"):
            grouped[label]["flagged"] += 1

    sorted_items = sorted(grouped.items(), key=lambda kv: (kv[0] == fallback_label, -kv[1]["count"], kv[0]))[:8]
    rows = []
    for name, info in sorted_items:
        cnt = info["count"]
        rows.append({
            "name": name,
            "count": cnt,
            "flagged_count": info["flagged"],
            "avg_risk_score": round(info["score_sum"] / cnt, 1) if cnt > 0 else 0.0,
        })

    return {
        "labels": [r["name"] for r in rows],
        "counts": [r["count"] for r in rows],
        "flagged_counts": [r["flagged_count"] for r in rows],
        "avg_scores": [r["avg_risk_score"] for r in rows],
        "rows": rows,
    }


def _build_trend_series(docs, anchor_dt: datetime, mode: str) -> dict:
    """Builds daily, weekly, or monthly upload + suspicious + high-risk fraud trend series."""
    bucket_keys = []
    uploads = defaultdict(int)
    suspicious = defaultdict(int)
    fraud = defaultdict(int)

    if mode == "daily":
        # Last 14 days ending at anchor_dt
        start_day = datetime(anchor_dt.year, anchor_dt.month, anchor_dt.day) - timedelta(days=13)
        for i in range(14):
            day_dt = start_day + timedelta(days=i)
            key = day_dt.strftime("%d %b")
            bucket_keys.append((day_dt.strftime("%Y-%m-%d"), key))
        doc_key_fn = lambda dt: dt.strftime("%Y-%m-%d")
    elif mode == "weekly":
        # Last 8 ISO-like Monday weeks
        monday = datetime(anchor_dt.year, anchor_dt.month, anchor_dt.day) - timedelta(days=anchor_dt.weekday())
        start_wk = monday - timedelta(weeks=7)
        for i in range(8):
            wk_dt = start_wk + timedelta(weeks=i)
            key = f"Wk {wk_dt.strftime('%d %b')}"
            bucket_keys.append((wk_dt.strftime("%Y-%m-%d"), key))
        def doc_key_fn(dt):
            wk_start = datetime(dt.year, dt.month, dt.day) - timedelta(days=dt.weekday())
            return wk_start.strftime("%Y-%m-%d")
    else:
        # Past 6 months (compatible with original monthly chart)
        seen = set()
        for i in range(5, -1, -1):
            m_dt = anchor_dt - timedelta(days=i * 30)
            m_key = m_dt.strftime("%b %Y")
            if m_key not in seen:
                seen.add(m_key)
                bucket_keys.append((m_key, m_key))
        doc_key_fn = lambda dt: dt.strftime("%b %Y")

    valid_ids = {b_id for b_id, _ in bucket_keys}
    for d in docs:
        if not d.upload_timestamp:
            continue
        b_id = doc_key_fn(d.upload_timestamp)
        if b_id in valid_ids:
            uploads[b_id] += 1
            lvl, _ = _effective_risk_level_and_score(d)
            if lvl in ("medium", "high", "critical"):
                suspicious[b_id] += 1
            if lvl in ("high", "critical"):
                fraud[b_id] += 1

    return {
        "labels": [label for _, label in bucket_keys],
        "uploads": [uploads[b_id] for b_id, _ in bucket_keys],
        "suspicious": [suspicious[b_id] for b_id, _ in bucket_keys],
        "fraud": [fraud[b_id] for b_id, _ in bucket_keys],
    }


def _compute_ocr_stats(docs) -> dict:
    """Computes OCR confidence band distribution and per-engine average accuracy/confidence."""
    bands = {"High (>=85%)": 0, "Fair (60-84%)": 0, "Low (<60%)": 0, "Unscored": 0}
    engine_acc = defaultdict(lambda: {"sum": 0.0, "count": 0})
    scored_confs = []

    for d in docs:
        conf = d.average_confidence
        if conf is not None and conf > 0:
            pct = conf * 100.0 if conf <= 1.0 else float(conf)
            scored_confs.append(pct)
            if pct >= 85.0:
                bands["High (>=85%)"] += 1
            elif pct >= 60.0:
                bands["Fair (60-84%)"] += 1
            else:
                bands["Low (<60%)"] += 1

            eng = (d.ocr_method or "Unknown Engine").split("(")[0].strip() or "Unknown Engine"
            engine_acc[eng]["sum"] += pct
            engine_acc[eng]["count"] += 1
        else:
            bands["Unscored"] += 1

    avg_ocr_pct = round(sum(scored_confs) / len(scored_confs), 1) if scored_confs else 0.0
    engine_labels = list(engine_acc.keys()) if engine_acc else ["PyMuPDF", "Tesseract OCR"]
    engine_avgs = (
        [round(engine_acc[e]["sum"] / engine_acc[e]["count"], 1) for e in engine_labels]
        if engine_acc
        else [0.0, 0.0]
    )

    return {
        "average_confidence_pct": avg_ocr_pct,
        "band_labels": list(bands.keys()),
        "band_counts": list(bands.values()),
        "engine_labels": engine_labels,
        "engine_avg_confidence": engine_avgs,
    }


def _compute_processing_time_stats(docs) -> dict:
    """Computes pipeline processing time distribution (upload -> extraction/tamper scan) in seconds."""
    buckets = {"< 2s": 0, "2s - 5s": 0, "5s - 15s": 0, "15s - 60s": 0, "> 60s": 0}
    durations = []

    for d in docs:
        if d.upload_timestamp and d.tamper_scan_timestamp:
            diff_sec = (d.tamper_scan_timestamp - d.upload_timestamp).total_seconds()
            # Ignore rescans triggered days later (> 1 hour) when computing initial processing latency
            if 0 <= diff_sec <= 3600:
                durations.append(diff_sec)
                if diff_sec < 2.0:
                    buckets["< 2s"] += 1
                elif diff_sec < 5.0:
                    buckets["2s - 5s"] += 1
                elif diff_sec < 15.0:
                    buckets["5s - 15s"] += 1
                elif diff_sec < 60.0:
                    buckets["15s - 60s"] += 1
                else:
                    buckets["> 60s"] += 1

    sorted_d = sorted(durations)
    avg_sec = round(sum(durations) / len(durations), 2) if durations else 0.0
    median_sec = round(sorted_d[len(sorted_d) // 2], 2) if sorted_d else 0.0

    return {
        "labels": list(buckets.keys()),
        "counts": list(buckets.values()),
        "sample_count": len(durations),
        "avg_seconds": avg_sec,
        "median_seconds": median_sec,
    }


def _compute_fp_fn_analysis(docs) -> dict:
    """Computes AI vs Human False-Positive and False-Negative metrics."""
    tp = fp = tn = fn = pending = 0
    for d in docs:
        status = (d.verification_status or "pending").lower()
        if status not in ("verified", "rejected"):
            pending += 1
            continue
        lvl, score = _effective_risk_level_and_score(d)
        ai_flagged = score >= 50.0 or lvl in ("high", "critical")
        human_rejected = status == "rejected"

        if ai_flagged and human_rejected:
            tp += 1
        elif ai_flagged and not human_rejected:
            fp += 1
        elif not ai_flagged and not human_rejected:
            tn += 1
        else:
            fn += 1

    evaluated = tp + fp + tn + fn
    precision = round((tp / (tp + fp)) * 100.0, 1) if (tp + fp) > 0 else 100.0
    recall = round((tp / (tp + fn)) * 100.0, 1) if (tp + fn) > 0 else 100.0
    fpr = round((fp / (fp + tn)) * 100.0, 1) if (fp + tn) > 0 else 0.0
    fnr = round((fn / (fn + tp)) * 100.0, 1) if (fn + tp) > 0 else 0.0
    agreement = round(((tp + tn) / evaluated) * 100.0, 1) if evaluated > 0 else 100.0

    return {
        "evaluated_count": evaluated,
        "pending_unadjudicated": pending,
        "true_positive": tp,
        "false_positive": fp,
        "true_negative": tn,
        "false_negative": fn,
        "precision_pct": precision,
        "recall_pct": recall,
        "false_positive_rate_pct": fpr,
        "false_negative_rate_pct": fnr,
        "agreement_rate_pct": agreement,
        "labels": ["True Positive (TP)", "False Positive (FP)", "True Negative (TN)", "False Negative (FN)"],
        "counts": [tp, fp, tn, fn],
    }


def get_platform_analytics(
    facility: str = None,
    doc_type: str = None,
    time_range: str = "all",
    start_date: str = None,
    end_date: str = None,
) -> dict:
    """
    Computes comprehensive platform analytics covering KPIs, daily/weekly/monthly trends,
    suspicious trends, duplicate statistics, hospital & laboratory stats, test anomalies,
    OCR confidence, verification status, processing times, risk scores, fraud categories,
    and FP/FN analysis.
    """
    now = datetime.utcnow()
    start_dt, end_dt = _parse_date_bounds(time_range, start_date, end_date, now=now)

    q = MedicalDocument.query
    if start_dt:
        q = q.filter(MedicalDocument.upload_timestamp >= start_dt)
    if end_dt:
        q = q.filter(MedicalDocument.upload_timestamp <= end_dt)
    if doc_type and doc_type != "all":
        q = q.filter(MedicalDocument.document_type == doc_type)

    docs = q.all()
    doc_ids = [d.document_id for d in docs]
    total_docs = len(docs)

    # 1. Uploaded vs Processed & Verification Queue KPIs
    processed_count = sum(1 for d in docs if d.processing_status == "extracted")
    processing_pending_count = sum(1 for d in docs if d.processing_status in ("pending", "processing"))
    processing_failed_count = sum(1 for d in docs if d.processing_status == "failed")

    verified_count = sum(1 for d in docs if d.verification_status == "verified")
    pending_count = sum(1 for d in docs if d.verification_status == "pending")
    rejected_count = sum(1 for d in docs if d.verification_status == "rejected")
    completed_verification_count = verified_count + rejected_count

    # Effective risk classification & histogram buckets
    risk_dist = {"low": 0, "medium": 0, "high": 0, "critical": 0}
    score_buckets = {"0-20": 0, "21-40": 0, "41-60": 0, "61-80": 0, "81-100": 0}
    flagged_fraud_count = 0
    suspicious_count = 0

    for d in docs:
        lvl, score = _effective_risk_level_and_score(d)
        risk_dist[lvl] += 1
        if lvl in ("high", "critical"):
            flagged_fraud_count += 1
        if lvl in ("medium", "high", "critical"):
            suspicious_count += 1

        if score <= 20:
            score_buckets["0-20"] += 1
        elif score <= 40:
            score_buckets["21-40"] += 1
        elif score <= 60:
            score_buckets["41-60"] += 1
        elif score <= 80:
            score_buckets["61-80"] += 1
        else:
            score_buckets["81-100"] += 1

    clean_rate = round((verified_count / total_docs * 100), 1) if total_docs > 0 else 0.0
    fraud_rate = round((flagged_fraud_count / total_docs * 100), 1) if total_docs > 0 else 0.0

    # Billing discrepancy total amount (scoped when filtered)
    if doc_ids:
        billing_records = BillingAuditRecord.query.filter(BillingAuditRecord.bill_doc_id.in_(doc_ids)).all()
    else:
        billing_records = [] if (start_dt or end_dt or (doc_type and doc_type != "all")) else BillingAuditRecord.query.all()
    total_billing_discrepancy = sum(b.math_discrepancy_amount for b in billing_records)

    # 2. Time Series Trends (Monthly, Weekly, Daily + Suspicious)
    anchor_dt = end_dt if end_dt else now
    monthly_series = _build_trend_series(docs, anchor_dt, "monthly")
    weekly_series = _build_trend_series(docs, anchor_dt, "weekly")
    daily_series = _build_trend_series(docs, anchor_dt, "daily")

    # 3. Duplicate Statistics
    if doc_ids:
        dup_rows = DuplicateRecord.query.filter(DuplicateRecord.document_id.in_(doc_ids)).all()
    else:
        dup_rows = [] if (start_dt or end_dt or (doc_type and doc_type != "all")) else DuplicateRecord.query.all()

    dup_types = {"Exact SHA-256": 0, "Perceptual Visual (pHash)": 0, "Text Similarity": 0}
    cross_patient_dups = 0
    same_patient_dups = 0
    dup_doc_ids = set()
    for dup in dup_rows:
        dup_doc_ids.add(dup.document_id)
        if dup.match_type == "exact_sha256":
            dup_types["Exact SHA-256"] += 1
        elif dup.match_type == "perceptual_image_hash":
            dup_types["Perceptual Visual (pHash)"] += 1
        else:
            dup_types["Text Similarity"] += 1
        if dup.is_cross_patient_duplicate:
            cross_patient_dups += 1
        else:
            same_patient_dups += 1

    # 4. Hospital-wise & Laboratory-wise Statistics
    hospital_stats = _aggregate_facility_stats(docs, doc_ids, "hospital_name", "Unspecified Hospital")
    laboratory_stats = _aggregate_facility_stats(docs, doc_ids, "lab_name", "Unspecified Laboratory")

    # 5. Forensic Attack Vectors & Fraud Indicator Categories
    tamper_rows = TamperRecord.query.filter(TamperRecord.document_id.in_(doc_ids)).all() if doc_ids else []
    non_info_tampers = [t for t in tamper_rows if (t.severity or "").lower() != "info"]
    tamper_count = len(tamper_rows) if tamper_rows else 0
    duplicate_count = len(dup_rows)
    timeline_anomaly_count = sum(
        1 for d in docs if (d.unified_risk_score or 0) > 40 and "timeline" in (d.original_filename or "").lower()
    ) + sum(1 for t in non_info_tampers if t.detection_type == "date_timeline")

    rx_q = PrescriptionConsistencyRecord.query.filter(PrescriptionConsistencyRecord.consistency_status != "consistent")
    if doc_ids:
        rx_q = rx_q.filter(
            (PrescriptionConsistencyRecord.clinical_doc_id.in_(doc_ids))
            | (PrescriptionConsistencyRecord.prescription_doc_id.in_(doc_ids))
        )
    inconsistent_rx_count = rx_q.count() if (doc_ids or not (start_dt or end_dt)) else 0

    bill_flag_q = BillingAuditRecord.query.filter(BillingAuditRecord.audit_status != "clean")
    if doc_ids:
        bill_flag_q = bill_flag_q.filter(BillingAuditRecord.bill_doc_id.in_(doc_ids))
    billing_flag_count = bill_flag_q.count() if (doc_ids or not (start_dt or end_dt)) else 0

    vector_labels = [
        "Tampering & Font Alteration",
        "Exact / Perceptual Duplicate",
        "Timeline Anomaly",
        "Prescription Inconsistency",
        "Billing Discrepancy",
    ]
    vector_counts = [
        tamper_count,
        duplicate_count,
        timeline_anomaly_count,
        inconsistent_rx_count,
        billing_flag_count,
    ]

    # Granular Fraud Indicator Categories
    indicator_map = defaultdict(int)
    type_pretty = {
        "font_inconsistency": "Font Alteration",
        "pdf_metadata": "PDF Metadata Anomaly",
        "image_ela": "Image ELA Tampering",
        "duplicate_collision": "Cross-Patient Collision",
        "date_timeline": "Timeline Paradox",
        "ADVANCED_IMAGE_FORENSICS": "Copy-Move / Image Forensics",
    }
    for t in non_info_tampers:
        indicator_map[type_pretty.get(t.detection_type, t.detection_type.replace("_", " ").title())] += 1
    if cross_patient_dups:
        indicator_map["Cross-Patient Duplicate"] += cross_patient_dups
    if billing_flag_count:
        indicator_map["Billing Math Discrepancy"] += billing_flag_count
    if inconsistent_rx_count:
        indicator_map["Rx Inconsistency"] += inconsistent_rx_count

    fraud_indicator_categories = {
        "labels": list(indicator_map.keys()) if indicator_map else ["No Active Fraud Indicators"],
        "counts": list(indicator_map.values()) if indicator_map else [0],
    }

    # 6. Top Lab Biomarker Outliers (Test-wise Anomaly Distribution)
    outlier_counts = defaultdict(int)
    if doc_ids:
        lab_fields = ExtractedField.query.filter(
            ExtractedField.document_id.in_(doc_ids),
            ExtractedField.field_category.in_(["lab_test", "all_tests"]),
        ).all()
    else:
        lab_fields = ExtractedField.query.filter(
            ExtractedField.field_category.in_(["lab_test", "all_tests"])
        ).all() if not (start_dt or end_dt or (doc_type and doc_type != "all")) else []

    for f in lab_fields:
        val = f.display_value
        if not val or val == "N/A":
            continue
        is_flagged_text = any(tok in val.lower() for tok in ("high", "low", "abnormal", "critical", "borderline"))
        is_oor = bool(f.reference_range and is_value_out_of_range(val, f.reference_range))
        if is_oor or is_flagged_text:
            test_name = (f.field_label or f.field_name or "Test").strip().title()
            outlier_counts[test_name] += 1

    top_outliers = sorted(outlier_counts.items(), key=lambda x: x[1], reverse=True)[:8]
    outlier_labels = [k for k, _ in top_outliers] if top_outliers else ["Fasting Glucose", "HbA1c", "Hemoglobin", "Cholesterol", "Creatinine"]
    outlier_values = [v for _, v in top_outliers] if top_outliers else [0, 0, 0, 0, 0]

    # 7. OCR Accuracy, Verification Queue, Processing Time, FP/FN
    ocr_stats = _compute_ocr_stats(docs)
    processing_time_stats = _compute_processing_time_stats(docs)
    fp_fn_analysis = _compute_fp_fn_analysis(docs)

    return {
        "kpis": {
            "total_documents": total_docs,
            "total_uploaded": total_docs,
            "total_processed": processed_count,
            "processing_pending_count": processing_pending_count,
            "processing_failed_count": processing_failed_count,
            "verified_count": verified_count,
            "pending_count": pending_count,
            "rejected_count": rejected_count,
            "completed_verification_count": completed_verification_count,
            "flagged_fraud_count": flagged_fraud_count,
            "suspicious_count": suspicious_count,
            "verified_clean_rate": clean_rate,
            "fraud_rate_pct": fraud_rate,
            "total_billing_discrepancy_amount": round(total_billing_discrepancy, 2),
            "total_duplicates": duplicate_count,
            "cross_patient_duplicates": cross_patient_dups,
            "avg_ocr_confidence_pct": ocr_stats["average_confidence_pct"],
            "avg_processing_seconds": processing_time_stats["avg_seconds"],
        },
        "risk_distribution": risk_dist,
        "risk_score_distribution": {
            "labels": list(score_buckets.keys()),
            "counts": list(score_buckets.values()),
        },
        "trends": {
            "labels": monthly_series["labels"],
            "uploads": monthly_series["uploads"],
            "fraud": monthly_series["fraud"],
            "suspicious": monthly_series["suspicious"],
            "daily": daily_series,
            "weekly": weekly_series,
            "monthly": monthly_series,
        },
        "duplicate_stats": {
            "total_matches": duplicate_count,
            "unique_flagged_documents": len(dup_doc_ids),
            "cross_patient_count": cross_patient_dups,
            "same_patient_count": same_patient_dups,
            "labels": list(dup_types.keys()),
            "counts": list(dup_types.values()),
        },
        "hospital_stats": hospital_stats,
        "laboratory_stats": laboratory_stats,
        "attack_vectors": {
            "labels": vector_labels,
            "counts": vector_counts,
        },
        "fraud_indicator_categories": fraud_indicator_categories,
        "biomarker_outliers": {
            "labels": outlier_labels,
            "counts": outlier_values,
        },
        "ocr_stats": ocr_stats,
        "verification_stats": {
            "labels": ["Pending Review", "Completed - Verified", "Completed - Rejected"],
            "counts": [pending_count, verified_count, rejected_count],
            "pending": pending_count,
            "completed": completed_verification_count,
            "verified": verified_count,
            "rejected": rejected_count,
        },
        "processing_time_stats": processing_time_stats,
        "fp_fn_analysis": fp_fn_analysis,
        "institution_analytics": get_institution_analytics(
            time_range=time_range,
            start_date=start_date,
            end_date=end_date,
            doc_type=doc_type,
        ),
        "filter_meta": {
            "time_range": time_range,
            "start_date": start_date or "",
            "end_date": end_date or "",
            "doc_type": doc_type or "all",
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        },
    }


def _build_duplicate_trend_series(dup_records, anchor_dt: datetime, mode: str) -> dict:
    """Builds daily (14d), weekly (8w), or monthly (6m) duplicate detection trend series."""
    bucket_keys = []
    total_dups = defaultdict(int)
    cross_patient = defaultdict(int)
    same_patient = defaultdict(int)

    if mode == "daily":
        for offset in range(13, -1, -1):
            d = (anchor_dt - timedelta(days=offset)).strftime("%Y-%m-%d")
            bucket_keys.append(d)
    elif mode == "weekly":
        current_monday = anchor_dt - timedelta(days=anchor_dt.weekday())
        for offset in range(7, -1, -1):
            wk = (current_monday - timedelta(weeks=offset)).strftime("%Y-%m-%d")
            bucket_keys.append(wk)
    else:
        y, m = anchor_dt.year, anchor_dt.month
        months = []
        for _ in range(6):
            months.append(f"{y:04d}-{m:02d}")
            m -= 1
            if m == 0:
                m = 12
                y -= 1
        bucket_keys = list(reversed(months))

    for rec in dup_records:
        ts = rec.detected_at or anchor_dt
        if mode == "daily":
            key = ts.strftime("%Y-%m-%d")
        elif mode == "weekly":
            wk_monday = ts - timedelta(days=ts.weekday())
            key = wk_monday.strftime("%Y-%m-%d")
        else:
            key = ts.strftime("%Y-%m")
        if key in bucket_keys:
            total_dups[key] += 1
            if rec.is_cross_patient_duplicate:
                cross_patient[key] += 1
            else:
                same_patient[key] += 1

    labels = []
    for k in bucket_keys:
        if mode == "daily":
            labels.append(datetime.strptime(k, "%Y-%m-%d").strftime("%b %d"))
        elif mode == "weekly":
            labels.append(f"Wk {datetime.strptime(k, '%Y-%m-%d').strftime('%b %d')}")
        else:
            labels.append(datetime.strptime(k, "%Y-%m").strftime("%b %Y"))

    return {
        "labels": labels,
        "total_duplicates": [total_dups[k] for k in bucket_keys],
        "cross_patient_duplicates": [cross_patient[k] for k in bucket_keys],
        "same_patient_duplicates": [same_patient[k] for k in bucket_keys],
    }


def get_institution_analytics(
    time_range: str = "all",
    start_date: str = None,
    end_date: str = None,
    doc_type: str = None,
    min_sample_size: int = DEFAULT_MIN_SAMPLE_SIZE,
    verified_only: bool = False,
) -> dict:
    """
    Computes comprehensive Module 11 Hospital & Laboratory Administrative Analytics:
    - Hospital-wise report & upload statistics + verification workload backlog
    - Laboratory-wise processing statistics + turnaround time analysis (processing & verification)
    - Missing information & manual correction statistics
    - Duplicate report trends (daily/weekly/monthly) & per-institution collisions
    - Test-wise anomaly statistics (clinical/data-quality only)
    - Repeated document quality issues grouped by institution
    - Verified-data prioritization & minimum sample-size reliability gating
    """
    min_sample_size = max(1, int(min_sample_size or DEFAULT_MIN_SAMPLE_SIZE))
    now = datetime.utcnow()
    start_dt, end_dt = _parse_date_bounds(time_range, start_date, end_date, now=now)

    query = MedicalDocument.query
    if doc_type and doc_type.lower() != "all":
        query = query.filter(MedicalDocument.document_type == doc_type)
    if start_dt:
        query = query.filter(MedicalDocument.upload_timestamp >= start_dt)
    if end_dt:
        query = query.filter(MedicalDocument.upload_timestamp <= end_dt)
    if verified_only:
        query = query.filter(MedicalDocument.verification_status == "verified")

    docs = query.order_by(MedicalDocument.upload_timestamp.desc()).all()
    total_docs = len(docs)
    verified_docs_count = sum(1 for d in docs if d.verification_status == "verified")
    doc_ids = [d.document_id for d in docs]
    doc_by_id = {d.document_id: d for d in docs}

    empty_trends = {
        gran: _build_duplicate_trend_series([], now, gran)
        for gran in ("daily", "weekly", "monthly")
    }
    if not docs:
        return {
            "governance": {
                "min_sample_size": min_sample_size,
                "verified_only": bool(verified_only),
                "total_documents": 0,
                "verified_documents": 0,
                "verified_coverage_pct": 0.0,
                "non_fraud_disclaimer": NON_FRAUD_INSTITUTION_DISCLAIMER,
            },
            "hospitals": [],
            "laboratories": [],
            "hospital_upload_summary": {
                "total_uploads": 0,
                "total_hospitals": 0,
                "sufficient_sample_hospitals": 0,
                "pending_backlog_total": 0,
                "doc_types": {},
            },
            "laboratory_processing_summary": {
                "total_labs": 0,
                "sufficient_sample_labs": 0,
                "extracted_count": 0,
                "failed_count": 0,
                "pending_count": 0,
                "avg_processing_seconds": 0.0,
                "avg_verification_tat_hours": 0.0,
            },
            "missing_info_stats": {
                "total_docs_evaluated": 0,
                "docs_with_missing_fields": 0,
                "missing_info_rate_pct": 0.0,
                "labels": [],
                "counts": [],
                "by_field": [],
            },
            "correction_stats": {
                "total_field_corrections": 0,
                "corrected_documents_count": 0,
                "corrected_document_rate_pct": 0.0,
                "top_corrected_fields": [],
            },
            "duplicate_trends": empty_trends,
            "test_anomaly_stats": {
                "rows": [],
                "labels": [],
                "anomaly_counts": [],
                "anomaly_rates": [],
                "note": "Clinical/data-quality outlier frequency only; higher counts do not establish fraud.",
            },
            "quality_issues": {
                "total_issue_events": 0,
                "repeated_institution_count": 0,
                "issue_type_counts": {},
                "institution_alerts": [],
            },
        }

    # Bulk fetch related records once to keep analytics fast and N+1-free
    all_fields = ExtractedField.query.filter(ExtractedField.document_id.in_(doc_ids)).all()
    fields_by_doc = defaultdict(list)
    field_by_id = {}
    for f in all_fields:
        fields_by_doc[f.document_id].append(f)
        field_by_id[f.field_id] = f

    field_ids = list(field_by_id.keys())
    correction_history = (
        FieldCorrectionHistory.query.filter(FieldCorrectionHistory.field_id.in_(field_ids)).all()
        if field_ids
        else []
    )
    verif_cases = (
        VerificationCase.query.filter(VerificationCase.document_id.in_(doc_ids))
        .order_by(VerificationCase.created_at.desc())
        .all()
    )
    first_case_ts_by_doc = {}
    for vc in verif_cases:
        # Take latest completed decision timestamp as verification turnaround endpoint
        if vc.document_id not in first_case_ts_by_doc:
            first_case_ts_by_doc[vc.document_id] = vc.created_at

    dup_records = DuplicateRecord.query.filter(
        db.or_(
            DuplicateRecord.document_id.in_(doc_ids),
            DuplicateRecord.matched_document_id.in_(doc_ids),
        )
    ).all()
    dup_docs_set = set()
    dup_count_by_doc = defaultdict(int)
    for dr in dup_records:
        if dr.document_id in doc_by_id:
            dup_docs_set.add(dr.document_id)
            dup_count_by_doc[dr.document_id] += 1
        if dr.matched_document_id in doc_by_id:
            dup_docs_set.add(dr.matched_document_id)
            dup_count_by_doc[dr.matched_document_id] += 1

    patient_ids = list({d.patient_id for d in docs if d.patient_id})
    patients_by_id = (
        {p.patient_id: p for p in Patient.query.filter(Patient.patient_id.in_(patient_ids)).all()}
        if patient_ids
        else {}
    )

    # Track per-document corrections (merging FieldCorrectionHistory + ExtractedField.is_corrected)
    corr_count_by_doc = defaultdict(int)
    corr_field_names = defaultdict(int)
    seen_corrected_field_ids = set()
    for ch in correction_history:
        ef = field_by_id.get(ch.field_id)
        if not ef:
            continue
        corr_count_by_doc[ef.document_id] += 1
        corr_field_names[ef.field_label or ef.field_name] += 1
        seen_corrected_field_ids.add(ef.field_id)
    for f in all_fields:
        if f.is_corrected and f.field_id not in seen_corrected_field_ids:
            corr_count_by_doc[f.document_id] += 1
            corr_field_names[f.field_label or f.field_name] += 1

    # Missing-field checklist specs
    missing_specs = [
        ("patient_name", "Patient Name"),
        ("doctor_name", "Doctor / Signatory"),
        ("report_date", "Report Date"),
        ("report_no", "Report Number"),
        ("facility_name", "Hospital / Lab Name"),
    ]
    missing_counts_global = {key: 0 for key, _ in missing_specs}
    docs_with_missing = 0

    # Test-wise anomaly stats (verified & total)
    test_eval = defaultdict(lambda: {"total": 0, "anomalies": 0, "verified_total": 0, "verified_anomalies": 0})
    issue_type_totals = defaultdict(int)

    def _new_inst_bucket():
        return {
            "total_reports": 0,
            "verified_reports": 0,
            "rejected_reports": 0,
            "pending_reports": 0,
            "flagged_reports": 0,
            "verified_flagged_reports": 0,
            "risk_sum": 0.0,
            "verified_risk_sum": 0.0,
            "doc_types": defaultdict(int),
            "extracted_count": 0,
            "failed_count": 0,
            "processing_pending_count": 0,
            "ocr_sum": 0.0,
            "ocr_count": 0,
            "ocr_engines": defaultdict(int),
            "proc_seconds": [],
            "verif_tat_hours": [],
            "missing_info_docs": 0,
            "missing_field_events": 0,
            "correction_events": 0,
            "corrected_docs": 0,
            "duplicate_events": 0,
            "duplicate_docs": 0,
            "quality_issues": defaultdict(int),
            "quality_issue_docs": 0,
        }

    hospital_buckets = defaultdict(_new_inst_bucket)
    lab_buckets = defaultdict(_new_inst_bucket)
    global_doc_types = defaultdict(int)
    global_proc_secs = []
    global_verif_hours = []

    for doc in docs:
        d_fields = fields_by_doc.get(doc.document_id, [])
        val_map = {}
        hosp_label = None
        lab_label = None
        unit_issue_in_doc = False

        for f in d_fields:
            eff_val = (f.corrected_value if f.is_corrected and f.corrected_value else f.extracted_value) or ""
            eff_val_clean = eff_val.strip()
            if f.field_name and eff_val_clean:
                val_map[f.field_name] = eff_val_clean
            if f.field_name == "hospital_name" and not hosp_label:
                hosp_label = _clean_facility_label(eff_val_clean)
            elif f.field_name == "lab_name" and not lab_label:
                lab_label = _clean_facility_label(eff_val_clean)
            if f.field_category == "lab_test":
                test_lbl = (f.field_label or f.field_name or "Unknown Test").strip()
                test_eval[test_lbl]["total"] += 1
                if doc.verification_status == "verified":
                    test_eval[test_lbl]["verified_total"] += 1
                if eff_val_clean and f.reference_range and is_value_out_of_range(eff_val_clean, f.reference_range):
                    test_eval[test_lbl]["anomalies"] += 1
                    if doc.verification_status == "verified":
                        test_eval[test_lbl]["verified_anomalies"] += 1
                if eff_val_clean and any(ch.isdigit() for ch in eff_val_clean) and not (f.unit and f.unit.strip()):
                    unit_issue_in_doc = True

        hosp_name = hosp_label or "Unspecified Hospital"
        lab_name = lab_label or "Unspecified Laboratory"

        # Evaluate missing fields cleanly using Patient/MedicalDocument fallbacks
        pat = patients_by_id.get(doc.patient_id)
        has_patient = bool(val_map.get("patient_name") or (pat and pat.full_name))
        has_doctor = bool(val_map.get("doctor_name"))
        has_rdate = bool(val_map.get("report_date") or (doc.report_date and doc.report_date.strip()))
        has_rno = bool(val_map.get("report_no") or val_map.get("report_number") or (doc.report_number and doc.report_number.strip()))
        has_facility = bool(hosp_label or lab_label)

        doc_missing = []
        if not has_patient:
            doc_missing.append("patient_name")
        if not has_doctor:
            doc_missing.append("doctor_name")
        if not has_rdate:
            doc_missing.append("report_date")
        if not has_rno:
            doc_missing.append("report_no")
        if not has_facility:
            doc_missing.append("facility_name")

        for mk in doc_missing:
            missing_counts_global[mk] += 1
        if doc_missing:
            docs_with_missing += 1

        # Compute doc-level quality defect categories
        doc_issues = []
        if doc.processing_status == "failed":
            doc_issues.append("processing_failure")
        if doc.average_confidence is not None and float(doc.average_confidence) > 0 and float(doc.average_confidence) < 0.60:
            doc_issues.append("low_ocr_confidence")
        if len(doc_missing) >= 2:
            doc_issues.append("missing_metadata")
        if unit_issue_in_doc:
            doc_issues.append("missing_units")
        doc_corr = corr_count_by_doc.get(doc.document_id, 0)
        if doc_corr >= 2:
            doc_issues.append("high_manual_corrections")

        for iss in doc_issues:
            issue_type_totals[iss] += 1

        # Risk & turnaround calculations
        eff_level, eff_score = _effective_risk_level_and_score(doc)
        is_flagged = eff_level in ("medium", "high", "critical")
        is_verified = doc.verification_status == "verified"
        is_rejected = doc.verification_status == "rejected"
        is_pending = doc.verification_status == "pending"
        proc_sec = None
        if doc.upload_timestamp and doc.tamper_scan_timestamp and doc.tamper_scan_timestamp >= doc.upload_timestamp:
            proc_sec = (doc.tamper_scan_timestamp - doc.upload_timestamp).total_seconds()
            global_proc_secs.append(proc_sec)

        verif_end = doc.verified_at or first_case_ts_by_doc.get(doc.document_id)
        verif_hrs = None
        if doc.upload_timestamp and verif_end and verif_end >= doc.upload_timestamp:
            verif_hrs = (verif_end - doc.upload_timestamp).total_seconds() / 3600.0
            global_verif_hours.append(verif_hrs)

        dtype = doc.document_type or "lab_report"
        global_doc_types[dtype] += 1

        # Update both Hospital bucket and Laboratory bucket cleanly
        for bucket in (hospital_buckets[hosp_name], lab_buckets[lab_name]):
            bucket["total_reports"] += 1
            if is_verified:
                bucket["verified_reports"] += 1
                bucket["verified_risk_sum"] += eff_score
            elif is_rejected:
                bucket["rejected_reports"] += 1
            else:
                bucket["pending_reports"] += 1

            if is_flagged:
                bucket["flagged_reports"] += 1
                if is_verified:
                    bucket["verified_flagged_reports"] += 1
            bucket["risk_sum"] += eff_score
            bucket["doc_types"][dtype] += 1

            if doc.processing_status == "extracted":
                bucket["extracted_count"] += 1
            elif doc.processing_status == "failed":
                bucket["failed_count"] += 1
            else:
                bucket["processing_pending_count"] += 1

            if doc.average_confidence is not None and float(doc.average_confidence) > 0:
                bucket["ocr_sum"] += float(doc.average_confidence) * 100.0
                bucket["ocr_count"] += 1
            bucket["ocr_engines"][doc.ocr_method or "Pending / Unknown"] += 1

            if proc_sec is not None:
                bucket["proc_seconds"].append(proc_sec)
            if verif_hrs is not None:
                bucket["verif_tat_hours"].append(verif_hrs)

            if doc_missing:
                bucket["missing_info_docs"] += 1
                bucket["missing_field_events"] += len(doc_missing)
            if doc_corr > 0:
                bucket["corrected_docs"] += 1
                bucket["correction_events"] += doc_corr
            if doc.document_id in dup_docs_set:
                bucket["duplicate_docs"] += 1
                bucket["duplicate_events"] += dup_count_by_doc[doc.document_id]
            if doc_issues:
                bucket["quality_issue_docs"] += 1
                for iss in doc_issues:
                    bucket["quality_issues"][iss] += 1

    total_pending_backlog = sum(b["pending_reports"] for b in hospital_buckets.values())
    quality_alerts = []

    def _serialize_institutions(buckets_map: dict, inst_kind: str) -> list:
        rows = []
        for name, b in buckets_map.items():
            cnt = b["total_reports"]
            ver_cnt = b["verified_reports"]
            sample_ok = cnt >= min_sample_size
            ver_sample_ok = ver_cnt >= min_sample_size
            if ver_sample_ok:
                sample_label = "Sufficient Verified Sample"
            elif sample_ok:
                sample_label = "Sufficient Sample (Low Verified)"
            else:
                sample_label = f"Insufficient Sample (<{min_sample_size})"

            completed_verif = b["verified_reports"] + b["rejected_reports"]
            completion_rate = round((completed_verif / cnt) * 100.0, 1) if cnt else 0.0
            backlog_share = round((b["pending_reports"] / total_pending_backlog) * 100.0, 1) if total_pending_backlog else 0.0
            proc_success = round((b["extracted_count"] / cnt) * 100.0, 1) if cnt else 0.0
            avg_ocr = round(b["ocr_sum"] / b["ocr_count"], 1) if b["ocr_count"] else 0.0
            avg_proc_s = round(sum(b["proc_seconds"]) / len(b["proc_seconds"]), 2) if b["proc_seconds"] else 0.0
            med_proc_s = round(statistics.median(b["proc_seconds"]), 2) if b["proc_seconds"] else 0.0
            avg_tat_h = round(sum(b["verif_tat_hours"]) / len(b["verif_tat_hours"]), 2) if b["verif_tat_hours"] else 0.0
            med_tat_h = round(statistics.median(b["verif_tat_hours"]), 2) if b["verif_tat_hours"] else 0.0

            ver_flag_rate = (
                round((b["verified_flagged_reports"] / ver_cnt) * 100.0, 1)
                if ver_cnt > 0
                else None
            )
            flag_rate = round((b["flagged_reports"] / cnt) * 100.0, 1) if cnt else 0.0
            missing_rate = round((b["missing_info_docs"] / cnt) * 100.0, 1) if cnt else 0.0
            corr_rate = round((b["corrected_docs"] / cnt) * 100.0, 1) if cnt else 0.0
            total_quality_events = sum(b["quality_issues"].values())
            repeated_issues = total_quality_events >= 2 and b["quality_issue_docs"] >= 2

            entry = {
                "name": name,
                "institution_type": inst_kind,
                "total_reports": cnt,
                "verified_reports": ver_cnt,
                "rejected_reports": b["rejected_reports"],
                "pending_reports": b["pending_reports"],
                "sample_sufficient": sample_ok,
                "verified_sample_sufficient": ver_sample_ok,
                "sample_status_label": sample_label,
                "flagged_reports": b["flagged_reports"],
                "flag_rate_pct": flag_rate,
                "verified_flagged_reports": b["verified_flagged_reports"],
                "verified_flag_rate_pct": ver_flag_rate,
                "avg_risk_score": round(b["risk_sum"] / cnt, 1) if cnt else 0.0,
                "doc_types": dict(b["doc_types"]),
                "completed_verifications": completed_verif,
                "completion_rate_pct": completion_rate,
                "backlog_share_pct": backlog_share,
                "extracted_count": b["extracted_count"],
                "failed_count": b["failed_count"],
                "processing_pending_count": b["processing_pending_count"],
                "processing_success_rate_pct": proc_success,
                "avg_ocr_confidence_pct": avg_ocr,
                "ocr_engines": dict(b["ocr_engines"]),
                "avg_processing_seconds": avg_proc_s,
                "median_processing_seconds": med_proc_s,
                "avg_verification_tat_hours": avg_tat_h,
                "median_verification_tat_hours": med_tat_h,
                "missing_info_docs": b["missing_info_docs"],
                "missing_info_rate_pct": missing_rate,
                "correction_events": b["correction_events"],
                "corrected_docs": b["corrected_docs"],
                "correction_rate_pct": corr_rate,
                "duplicate_events": b["duplicate_events"],
                "duplicate_docs": b["duplicate_docs"],
                "quality_issue_events": total_quality_events,
                "quality_issue_docs": b["quality_issue_docs"],
                "repeated_quality_issues": repeated_issues,
                "quality_breakdown": dict(b["quality_issues"]),
            }
            rows.append(entry)

            if total_quality_events > 0:
                quality_alerts.append({
                    "institution_name": name,
                    "institution_type": inst_kind,
                    "sample_sufficient": sample_ok,
                    "total_reports": cnt,
                    "quality_issue_events": total_quality_events,
                    "quality_issue_docs": b["quality_issue_docs"],
                    "repeated_quality_issues": repeated_issues,
                    "breakdown": dict(b["quality_issues"]),
                })

        # Sort sufficient-sample named institutions first, then by report volume
        rows.sort(
            key=lambda r: (
                0 if r["name"] not in ("Unspecified Hospital", "Unspecified Laboratory") else 1,
                0 if r["sample_sufficient"] else 1,
                -r["total_reports"],
                r["name"],
            )
        )
        return rows

    hospitals_list = _serialize_institutions(hospital_buckets, "hospital")
    labs_list = _serialize_institutions(lab_buckets, "laboratory")
    quality_alerts.sort(
        key=lambda a: (
            0 if a["repeated_quality_issues"] else 1,
            0 if a["sample_sufficient"] else 1,
            -a["quality_issue_events"],
        )
    )

    missing_by_field = [
        {
            "field": key,
            "label": lbl,
            "missing_count": missing_counts_global[key],
            "missing_rate_pct": round((missing_counts_global[key] / total_docs) * 100.0, 1) if total_docs else 0.0,
        }
        for key, lbl in missing_specs
    ]

    top_corr_fields = sorted(
        [{"field_name": k, "count": v} for k, v in corr_field_names.items()],
        key=lambda x: -x["count"],
    )[:10]

    duplicate_trends = {
        gran: _build_duplicate_trend_series(dup_records, now, gran)
        for gran in ("daily", "weekly", "monthly")
    }

    test_anomaly_rows = []
    for t_name, t_data in test_eval.items():
        if t_data["anomalies"] == 0:
            continue
        t_tot = t_data["total"]
        test_anomaly_rows.append({
            "test_name": t_name,
            "total_evaluated": t_tot,
            "anomaly_count": t_data["anomalies"],
            "anomaly_rate_pct": round((t_data["anomalies"] / t_tot) * 100.0, 1) if t_tot else 0.0,
            "verified_evaluated": t_data["verified_total"],
            "verified_anomaly_count": t_data["verified_anomalies"],
        })
    test_anomaly_rows.sort(key=lambda r: (-r["anomaly_count"], -r["anomaly_rate_pct"]))
    test_anomaly_rows = test_anomaly_rows[:12]

    return {
        "governance": {
            "min_sample_size": min_sample_size,
            "verified_only": bool(verified_only),
            "total_documents": total_docs,
            "verified_documents": verified_docs_count,
            "verified_coverage_pct": round((verified_docs_count / total_docs) * 100.0, 1) if total_docs else 0.0,
            "non_fraud_disclaimer": NON_FRAUD_INSTITUTION_DISCLAIMER,
        },
        "hospitals": hospitals_list,
        "laboratories": labs_list,
        "hospital_upload_summary": {
            "total_uploads": total_docs,
            "total_hospitals": len([h for h in hospitals_list if h["name"] != "Unspecified Hospital"]),
            "sufficient_sample_hospitals": sum(1 for h in hospitals_list if h["sample_sufficient"] and h["name"] != "Unspecified Hospital"),
            "pending_backlog_total": total_pending_backlog,
            "doc_types": dict(global_doc_types),
        },
        "laboratory_processing_summary": {
            "total_labs": len([l for l in labs_list if l["name"] != "Unspecified Laboratory"]),
            "sufficient_sample_labs": sum(1 for l in labs_list if l["sample_sufficient"] and l["name"] != "Unspecified Laboratory"),
            "extracted_count": sum(1 for d in docs if d.processing_status == "extracted"),
            "failed_count": sum(1 for d in docs if d.processing_status == "failed"),
            "pending_count": sum(1 for d in docs if d.processing_status not in ("extracted", "failed")),
            "avg_processing_seconds": round(sum(global_proc_secs) / len(global_proc_secs), 2) if global_proc_secs else 0.0,
            "avg_verification_tat_hours": round(sum(global_verif_hours) / len(global_verif_hours), 2) if global_verif_hours else 0.0,
        },
        "missing_info_stats": {
            "total_docs_evaluated": total_docs,
            "docs_with_missing_fields": docs_with_missing,
            "missing_info_rate_pct": round((docs_with_missing / total_docs) * 100.0, 1) if total_docs else 0.0,
            "labels": [item["label"] for item in missing_by_field],
            "counts": [item["missing_count"] for item in missing_by_field],
            "by_field": missing_by_field,
        },
        "correction_stats": {
            "total_field_corrections": sum(corr_count_by_doc.values()),
            "corrected_documents_count": len(corr_count_by_doc),
            "corrected_document_rate_pct": round((len(corr_count_by_doc) / total_docs) * 100.0, 1) if total_docs else 0.0,
            "top_corrected_fields": top_corr_fields,
        },
        "duplicate_trends": duplicate_trends,
        "test_anomaly_stats": {
            "rows": test_anomaly_rows,
            "labels": [r["test_name"] for r in test_anomaly_rows],
            "anomaly_counts": [r["anomaly_count"] for r in test_anomaly_rows],
            "anomaly_rates": [r["anomaly_rate_pct"] for r in test_anomaly_rows],
            "note": "Clinical/data-quality outlier frequency only; higher counts do not establish fraud.",
        },
        "quality_issues": {
            "total_issue_events": sum(issue_type_totals.values()),
            "repeated_institution_count": sum(1 for a in quality_alerts if a["repeated_quality_issues"]),
            "issue_type_counts": dict(issue_type_totals),
            "institution_alerts": quality_alerts,
        },
    }


def export_analytics_csv(analytics_data: dict) -> str:
    """Exports KPI and dimensional metrics to a clean CSV document."""
    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow(["MediTrust Forensic Healthcare Analytics Report"])
    writer.writerow(["Generated At", analytics_data["filter_meta"]["generated_at"]])
    writer.writerow(["Time Range", analytics_data["filter_meta"]["time_range"]])
    writer.writerow(["Document Type", analytics_data["filter_meta"]["doc_type"]])
    writer.writerow([])

    writer.writerow(["Executive Key Performance Indicators (KPIs)"])
    writer.writerow(["Metric", "Value"])
    k = analytics_data["kpis"]
    writer.writerow(["Total Processed Documents", k["total_documents"]])
    writer.writerow(["Total Reports Uploaded", k["total_uploaded"]])
    writer.writerow(["Total Reports Extracted/Processed", k["total_processed"]])
    writer.writerow(["Verified Clean Documents", k["verified_count"]])
    writer.writerow(["Pending Review Queue", k["pending_count"]])
    writer.writerow(["Rejected Manipulated Documents", k["rejected_count"]])
    writer.writerow(["Flagged Fraud Documents", k["flagged_fraud_count"]])
    writer.writerow(["Clean Authenticity Rate (%)", f"{k['verified_clean_rate']}%"])
    writer.writerow(["Fraud Prevalence Rate (%)", f"{k['fraud_rate_pct']}%"])
    writer.writerow(["Total Billing Discrepancy Amount (INR)", f"INR {k['total_billing_discrepancy_amount']:.2f}"])
    writer.writerow(["Average OCR Confidence (%)", f"{k['avg_ocr_confidence_pct']}%"])
    writer.writerow(["Average Processing Time (sec)", k["avg_processing_seconds"]])
    writer.writerow([])

    writer.writerow(["Forensic Risk Classification Breakdown"])
    writer.writerow(["Risk Level", "Document Count"])
    for lvl, cnt in analytics_data["risk_distribution"].items():
        writer.writerow([lvl.title(), cnt])
    writer.writerow([])

    writer.writerow(["Forensic Attack Vectors Breakdown"])
    writer.writerow(["Vector", "Detected Incidents"])
    for label, count in zip(analytics_data["attack_vectors"]["labels"], analytics_data["attack_vectors"]["counts"]):
        writer.writerow([label, count])
    writer.writerow([])

    inst = analytics_data.get("institution_analytics") or {}
    if inst:
        gov = inst.get("governance", {})
        writer.writerow(["Institution-Wise Administrative Analytics"])
        writer.writerow(["Policy Notice", gov.get("non_fraud_disclaimer", NON_FRAUD_INSTITUTION_DISCLAIMER)])
        writer.writerow(["Verified Coverage (%)", f"{gov.get('verified_coverage_pct', 0.0)}%"])
        writer.writerow(["Min Sample Size Threshold", gov.get("min_sample_size", DEFAULT_MIN_SAMPLE_SIZE)])
        writer.writerow([])
        writer.writerow([
            "Type", "Institution Name", "Total Reports", "Verified Reports",
            "Sample Status", "Pending Backlog", "Completion Rate (%)",
            "Avg OCR (%)", "Avg Proc (s)", "Avg Verif TAT (h)",
            "Missing Info Docs", "Correction Events", "Quality Issues",
        ])
        for row in inst.get("hospitals", []) + inst.get("laboratories", []):
            writer.writerow([
                row["institution_type"].title(),
                row["name"],
                row["total_reports"],
                row["verified_reports"],
                row["sample_status_label"],
                row["pending_reports"],
                row["completion_rate_pct"],
                row["avg_ocr_confidence_pct"],
                row["avg_processing_seconds"],
                row["avg_verification_tat_hours"],
                row["missing_info_docs"],
                row["correction_events"],
                row["quality_issue_events"],
            ])

    return output.getvalue()


def export_analytics_excel(analytics_data: dict) -> bytes:
    """Generates a multi-sheet formatted Excel (.xlsx) workbook of all dashboard statistics."""
    import xlsxwriter

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})

    header_fmt = wb.add_format({"bold": True, "bg_color": "#087E75", "font_color": "#FFFFFF", "border": 1})
    title_fmt = wb.add_format({"bold": True, "font_size": 14, "font_color": "#0F172A"})
    cell_fmt = wb.add_format({"border": 1})

    def write_table_sheet(sheet_name: str, title: str, headers: list, rows: list):
        ws = wb.add_worksheet(sheet_name[:31])
        ws.write(0, 0, title, title_fmt)
        for col_idx, h in enumerate(headers):
            ws.write(2, col_idx, h, header_fmt)
        for row_idx, r in enumerate(rows, start=3):
            for col_idx, val in enumerate(r):
                ws.write(row_idx, col_idx, val, cell_fmt)
        for col_idx in range(len(headers)):
            max_len = max([len(str(headers[col_idx]))] + [len(str(r[col_idx])) for r in rows] if rows else [12])
            ws.set_column(col_idx, col_idx, min(max_len + 4, 48))

    k = analytics_data["kpis"]
    meta = analytics_data["filter_meta"]
    kpi_rows = [
        ["Generated At", meta["generated_at"]],
        ["Time Range", meta["time_range"]],
        ["Start Date", meta.get("start_date") or "All"],
        ["End Date", meta.get("end_date") or "All"],
        ["Document Type", meta["doc_type"]],
        ["Total Reports Uploaded", k["total_uploaded"]],
        ["Total Reports Processed", k["total_processed"]],
        ["Verified Clean Documents", k["verified_count"]],
        ["Pending Review Queue", k["pending_count"]],
        ["Rejected Documents", k["rejected_count"]],
        ["Suspicious Reports (Med/High/Crit)", k["suspicious_count"]],
        ["Flagged Fraud (High/Crit)", k["flagged_fraud_count"]],
        ["Duplicate Matches", k["total_duplicates"]],
        ["Cross-Patient Duplicates", k["cross_patient_duplicates"]],
        ["Average OCR Confidence (%)", k["avg_ocr_confidence_pct"]],
        ["Average Processing Time (s)", k["avg_processing_seconds"]],
        ["Total Billing Discrepancy (INR)", k["total_billing_discrepancy_amount"]],
    ]
    write_table_sheet("KPI Summary", "MediTrust Dashboard & Graphs - Executive KPIs", ["Metric", "Value"], kpi_rows)

    trend_rows = []
    for gran in ("daily", "weekly", "monthly"):
        t = analytics_data["trends"][gran]
        for lbl, u, s, f in zip(t["labels"], t["uploads"], t["suspicious"], t["fraud"]):
            trend_rows.append([gran.title(), lbl, u, s, f])
    write_table_sheet("Upload & Fraud Trends", "Daily, Weekly & Monthly Trends", ["Granularity", "Period", "Uploads", "Suspicious", "High/Critical Fraud"], trend_rows)

    risk_rows = [[lvl.title(), cnt] for lvl, cnt in analytics_data["risk_distribution"].items()]
    risk_rows.append(["--- Score Histogram ---", "---"])
    for lbl, cnt in zip(analytics_data["risk_score_distribution"]["labels"], analytics_data["risk_score_distribution"]["counts"]):
        risk_rows.append([f"Score {lbl}", cnt])
    write_table_sheet("Risk & Score Dist", "Risk Level & Score Distribution", ["Bucket", "Document Count"], risk_rows)

    fac_rows = []
    for r in analytics_data["hospital_stats"]["rows"]:
        fac_rows.append(["Hospital", r["name"], r["count"], r["flagged_count"], r["avg_risk_score"]])
    for r in analytics_data["laboratory_stats"]["rows"]:
        fac_rows.append(["Laboratory", r["name"], r["count"], r["flagged_count"], r["avg_risk_score"]])
    write_table_sheet("Hospital & Lab Stats", "Hospital & Laboratory Report Statistics", ["Type", "Facility Name", "Total Reports", "Suspicious/Flagged", "Mean Risk Score"], fac_rows)

    dup_rows = [[l, c] for l, c in zip(analytics_data["duplicate_stats"]["labels"], analytics_data["duplicate_stats"]["counts"])]
    dup_rows.append(["Cross-Patient Collisions", analytics_data["duplicate_stats"]["cross_patient_count"]])
    dup_rows.append(["Same-Patient Duplicates", analytics_data["duplicate_stats"]["same_patient_count"]])
    for l, c in zip(analytics_data["fraud_indicator_categories"]["labels"], analytics_data["fraud_indicator_categories"]["counts"]):
        dup_rows.append([f"Indicator: {l}", c])
    write_table_sheet("Duplicates & Indicators", "Duplicate & Fraud Indicator Statistics", ["Category", "Count"], dup_rows)

    ops_rows = []
    for l, c in zip(analytics_data["ocr_stats"]["band_labels"], analytics_data["ocr_stats"]["band_counts"]):
        ops_rows.append(["OCR Confidence Band", l, c])
    for l, c in zip(analytics_data["processing_time_stats"]["labels"], analytics_data["processing_time_stats"]["counts"]):
        ops_rows.append(["Processing Latency", l, c])
    for l, c in zip(analytics_data["biomarker_outliers"]["labels"], analytics_data["biomarker_outliers"]["counts"]):
        ops_rows.append(["Test Anomaly", l, c])
    fp = analytics_data["fp_fn_analysis"]
    for l, c in zip(fp["labels"], fp["counts"]):
        ops_rows.append(["AI vs Human Alignment", l, c])
    write_table_sheet("OCR, Time, FP-FN", "OCR Accuracy, Processing Time, Anomalies & FP/FN", ["Dimension", "Category", "Count"], ops_rows)

    inst = analytics_data.get("institution_analytics") or {}
    if inst:
        inst_rows = []
        for row in inst.get("hospitals", []) + inst.get("laboratories", []):
            inst_rows.append([
                row["institution_type"].title(),
                row["name"],
                row["total_reports"],
                row["verified_reports"],
                row["sample_status_label"],
                row["pending_reports"],
                row["completion_rate_pct"],
                row["avg_ocr_confidence_pct"],
                row["avg_processing_seconds"],
                row["avg_verification_tat_hours"],
                row["missing_info_docs"],
                row["correction_events"],
                row["duplicate_events"],
                row["quality_issue_events"],
            ])
        write_table_sheet(
            "Institution Analytics",
            "Institution-Wise Administrative Analytics (Verified Data & Sample-Size Gated)",
            [
                "Type", "Institution Name", "Total", "Verified", "Sample Status",
                "Pending Backlog", "Completion %", "Avg OCR %", "Avg Proc (s)",
                "Verif TAT (h)", "Missing Info Docs", "Corrections", "Duplicates", "Quality Issues",
            ],
            inst_rows,
        )

    wb.close()
    buf.seek(0)
    return buf.getvalue()


def export_analytics_pdf(analytics_data: dict) -> bytes:
    """Generates a printable ReportLab PDF report summarizing all dashboard charts and metrics."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=36, bottomMargin=36, leftMargin=36, rightMargin=36)
    styles = getSampleStyleSheet()
    story = []

    meta = analytics_data["filter_meta"]
    k = analytics_data["kpis"]

    story.append(Paragraph("MediTrust Executive Dashboard & Forensic Analytics Report", styles["Title"]))
    story.append(
        Paragraph(
            f"Generated: {meta['generated_at']} | Filter Range: {meta['time_range']} | Document Type: {meta['doc_type']}",
            styles["Normal"],
        )
    )
    story.append(Spacer(1, 12))

    def add_section(heading: str, table_data: list):
        story.append(Paragraph(heading, styles["Heading2"]))
        tbl = Table(table_data, hAlign="LEFT")
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#087E75")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
            ("PADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(tbl)
        story.append(Spacer(1, 10))

    add_section("1. Core Volume, Verification & Risk KPIs", [
        ["Metric", "Value", "Metric", "Value"],
        ["Total Reports Uploaded", str(k["total_uploaded"]), "Total Reports Processed", str(k["total_processed"])],
        ["Verified Clean", str(k["verified_count"]), "Pending Verification", str(k["pending_count"])],
        ["Rejected Reports", str(k["rejected_count"]), "Suspicious (Med/High/Crit)", str(k["suspicious_count"])],
        ["Avg OCR Confidence", f"{k['avg_ocr_confidence_pct']}%", "Avg Processing Latency", f"{k['avg_processing_seconds']} s"],
        ["Duplicate Matches", str(k["total_duplicates"]), "Cross-Patient Collisions", str(k["cross_patient_duplicates"])],
    ])

    risk_rows = [["Risk Level", "Count"]] + [[lvl.title(), str(cnt)] for lvl, cnt in analytics_data["risk_distribution"].items()]
    add_section("2. Risk Level Distribution", risk_rows)

    hosp_rows = [["Hospital Name", "Reports", "Suspicious/Flagged", "Mean Risk"]] + [
        [r["name"][:38], str(r["count"]), str(r["flagged_count"]), str(r["avg_risk_score"])]
        for r in analytics_data["hospital_stats"]["rows"]
    ]
    if len(hosp_rows) > 1:
        add_section("3. Hospital-Wise Report Statistics", hosp_rows)

    lab_rows = [["Laboratory Name", "Reports", "Suspicious/Flagged", "Mean Risk"]] + [
        [r["name"][:38], str(r["count"]), str(r["flagged_count"]), str(r["avg_risk_score"])]
        for r in analytics_data["laboratory_stats"]["rows"]
    ]
    if len(lab_rows) > 1:
        add_section("4. Laboratory-Wise Report Statistics", lab_rows)

    anom_rows = [["Biomarker / Clinical Test", "Anomaly Count"]] + [
        [lbl, str(cnt)] for lbl, cnt in zip(analytics_data["biomarker_outliers"]["labels"], analytics_data["biomarker_outliers"]["counts"])
    ]
    add_section("5. Test-Wise Anomaly Distribution", anom_rows)

    fp = analytics_data["fp_fn_analysis"]
    add_section("6. False-Positive & False-Negative Analysis", [
        ["Classification", "Count", "Performance Metric", "Rate"],
        ["True Positive (TP)", str(fp["true_positive"]), "Precision", f"{fp['precision_pct']}%"],
        ["False Positive (FP)", str(fp["false_positive"]), "False Positive Rate", f"{fp['false_positive_rate_pct']}%"],
        ["True Negative (TN)", str(fp["true_negative"]), "Recall", f"{fp['recall_pct']}%"],
        ["False Negative (FN)", str(fp["false_negative"]), "AI-Human Agreement", f"{fp['agreement_rate_pct']}%"],
    ])

    inst = analytics_data.get("institution_analytics") or {}
    if inst:
        gov = inst.get("governance", {})
        story.append(Paragraph("7. Institution-Wise Administrative Notice", styles["Heading2"]))
        story.append(Paragraph(gov.get("non_fraud_disclaimer", NON_FRAUD_INSTITUTION_DISCLAIMER), styles["Normal"]))
        story.append(Spacer(1, 8))
        inst_tbl = [["Type", "Institution", "Total/Verif", "Sample Status", "Backlog", "TAT (h)", "Missing/Corr/Qual"]]
        for r in (inst.get("hospitals", [])[:8] + inst.get("laboratories", [])[:8]):
            inst_tbl.append([
                r["institution_type"].title()[:4],
                r["name"][:28],
                f"{r['total_reports']}/{r['verified_reports']}",
                "Sufficient" if r["sample_sufficient"] else f"Low (<{gov.get('min_sample_size', 3)})",
                str(r["pending_reports"]),
                str(r["avg_verification_tat_hours"]),
                f"{r['missing_info_docs']}/{r['correction_events']}/{r['quality_issue_events']}",
            ])
        if len(inst_tbl) > 1:
            add_section("8. Hospital & Laboratory Administrative Summary", inst_tbl)

    doc.build(story)
    buf.seek(0)
    return buf.getvalue()
