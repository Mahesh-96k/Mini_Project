"""
Module 6: Medical Test Analysis Service
Provides:
- Blood test result analysis (Haemoglobin, Blood Glucose, Cholesterol, RBC, WBC, Platelets, etc.)
- Test reference range validation & unit consistency checking
- Age- and sex-appropriate reference range support where validated
- Unusual / critical test value detection strictly classified as clinical or data-quality flags (NEVER automatic fraud proof)
- Previous vs. current blood panel comparison
- Critical laboratory result notification dispatch
"""

import re
import logging
from datetime import datetime, date
from typing import Optional, Dict, Any, List, Tuple

from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.notification import Notification

logger = logging.getLogger("meditrust.test_analysis")

NON_FRAUD_CLINICAL_DISCLAIMER = (
    "Unusual or out-of-range laboratory values reflect patient health status, physiological variation, "
    "or OCR/unit data-quality issues and are NOT treated as automatic evidence of fraud."
)

# Canonical blood test configuration with units, plausibility limits, panic thresholds, and age/sex reference ranges
BLOOD_TEST_STANDARDS: Dict[str, Dict[str, Any]] = {
    "Hemoglobin": {
        "aliases": ["hemoglobin", "haemoglobin", "hb", "hgb", "total hemoglobin"],
        "unit": "g/dL",
        "allowed_units": ["g/dl", "gm/dl", "g/100ml", "g%"],
        "plausible_min": 2.0,
        "plausible_max": 28.0,
        "critical_low": 7.0,
        "critical_high": 20.0,
        "ranges": {
            "pediatric": (11.5, 14.5, "Child (<12y): 11.5 - 14.5 g/dL"),
            "adult_male": (13.5, 17.5, "Adult Male: 13.5 - 17.5 g/dL"),
            "adult_female": (12.0, 15.5, "Adult Female: 12.0 - 15.5 g/dL"),
            "default": (12.0, 17.5, "General Adult: 12.0 - 17.5 g/dL"),
        },
    },
    "Blood Glucose (Fasting)": {
        "aliases": ["fasting blood sugar", "fasting glucose", "glucose fasting", "fbs", "blood glucose", "blood sugar", "glucose"],
        "unit": "mg/dL",
        "allowed_units": ["mg/dl", "mg%", "mg/100ml", "mmol/l"],
        "plausible_min": 15.0,
        "plausible_max": 1200.0,
        "critical_low": 45.0,
        "critical_high": 400.0,
        "ranges": {
            "pediatric": (70.0, 100.0, "Pediatric Fasting: 70 - 100 mg/dL"),
            "adult_male": (70.0, 99.0, "Adult Fasting: 70 - 99 mg/dL"),
            "adult_female": (70.0, 99.0, "Adult Fasting: 70 - 99 mg/dL"),
            "default": (70.0, 99.0, "Standard Fasting: 70 - 99 mg/dL"),
        },
    },
    "Postprandial Blood Sugar": {
        "aliases": ["postprandial blood sugar", "post-meal blood sugar", "ppbs", "pp blood sugar", "glucose pp"],
        "unit": "mg/dL",
        "allowed_units": ["mg/dl", "mg%", "mg/100ml", "mmol/l"],
        "plausible_min": 15.0,
        "plausible_max": 1200.0,
        "critical_low": 45.0,
        "critical_high": 450.0,
        "ranges": {
            "default": (70.0, 140.0, "Standard Postprandial: 70 - 140 mg/dL"),
        },
    },
    "HbA1c": {
        "aliases": ["hba1c", "glycated hemoglobin", "glycosylated hemoglobin", "a1c"],
        "unit": "%",
        "allowed_units": ["%", "percent"],
        "plausible_min": 2.5,
        "plausible_max": 22.0,
        "critical_low": None,
        "critical_high": 12.0,
        "ranges": {
            "default": (4.0, 5.6, "Standard Non-Diabetic: 4.0 - 5.6 %"),
        },
    },
    "Total Cholesterol": {
        "aliases": ["total cholesterol", "cholesterol total", "serum cholesterol", "cholesterol"],
        "unit": "mg/dL",
        "allowed_units": ["mg/dl", "mg%", "mg/100ml", "mmol/l"],
        "plausible_min": 30.0,
        "plausible_max": 1200.0,
        "critical_low": None,
        "critical_high": 500.0,
        "ranges": {
            "pediatric": (100.0, 170.0, "Pediatric Desirable: < 170 mg/dL"),
            "default": (100.0, 199.0, "Desirable Adult: < 200 mg/dL"),
        },
    },
    "HDL Cholesterol": {
        "aliases": ["hdl cholesterol", "hdl", "high density lipoprotein"],
        "unit": "mg/dL",
        "allowed_units": ["mg/dl", "mg%", "mg/100ml", "mmol/l"],
        "plausible_min": 5.0,
        "plausible_max": 200.0,
        "critical_low": 15.0,
        "critical_high": None,
        "ranges": {
            "adult_male": (40.0, 90.0, "Adult Male: >= 40 mg/dL"),
            "adult_female": (50.0, 100.0, "Adult Female: >= 50 mg/dL"),
            "default": (40.0, 90.0, "General Adult: >= 40 mg/dL"),
        },
    },
    "LDL Cholesterol": {
        "aliases": ["ldl cholesterol", "ldl", "low density lipoprotein"],
        "unit": "mg/dL",
        "allowed_units": ["mg/dl", "mg%", "mg/100ml", "mmol/l"],
        "plausible_min": 10.0,
        "plausible_max": 800.0,
        "critical_low": None,
        "critical_high": 300.0,
        "ranges": {
            "default": (0.0, 99.0, "Optimal Adult: < 100 mg/dL"),
        },
    },
    "RBC Count": {
        "aliases": ["rbc", "rbc count", "red blood cell", "red blood cell count", "erythrocytes", "total rbc"],
        "unit": "million/mcL",
        "allowed_units": ["million/mcl", "million/cumm", "mil/mcl", "mil/cumm", "x10^6/ul", "10^6/ul", "m/ul", "x10^12/l"],
        "plausible_min": 0.8,
        "plausible_max": 9.5,
        "critical_low": 2.0,
        "critical_high": 7.5,
        "ranges": {
            "pediatric": (4.0, 5.2, "Child (<12y): 4.0 - 5.2 million/mcL"),
            "adult_male": (4.5, 5.9, "Adult Male: 4.5 - 5.9 million/mcL"),
            "adult_female": (4.1, 5.1, "Adult Female: 4.1 - 5.1 million/mcL"),
            "default": (4.0, 5.9, "General Adult: 4.0 - 5.9 million/mcL"),
        },
    },
    "WBC Count": {
        "aliases": ["wbc", "wbc count", "white blood cell", "white blood cell count", "total wbc", "tlc", "total leukocyte count", "leukocytes"],
        "unit": "/mcL",
        "allowed_units": ["/mcl", "/cumm", "cells/cumm", "cells/mcl", "/ul", "/mm3", "cells/mm3", "x10^3/ul", "k/ul"],
        "plausible_min": 100.0,
        "plausible_max": 250000.0,
        "critical_low": 2000.0,
        "critical_high": 30000.0,
        "ranges": {
            "pediatric": (5000.0, 14000.0, "Pediatric (<12y): 5,000 - 14,000 /mcL"),
            "default": (4000.0, 11000.0, "Standard Adult: 4,000 - 11,000 /mcL"),
        },
    },
    "Platelet Count": {
        "aliases": ["platelet", "platelets", "platelet count", "plt", "thrombocytes"],
        "unit": "/mcL",
        "allowed_units": ["/mcl", "/cumm", "cells/cumm", "cells/mcl", "/ul", "/mm3", "lakhs/cumm", "x10^3/ul", "k/ul"],
        "plausible_min": 2000.0,
        "plausible_max": 2500000.0,
        "critical_low": 50000.0,
        "critical_high": 1000000.0,
        "ranges": {
            "default": (150000.0, 450000.0, "Standard Adult: 150,000 - 450,000 /mcL"),
        },
    },
    "Hematocrit (PCV)": {
        "aliases": ["hematocrit", "haematocrit", "pcv", "packed cell volume", "hct"],
        "unit": "%",
        "allowed_units": ["%", "percent", "vol%"],
        "plausible_min": 8.0,
        "plausible_max": 75.0,
        "critical_low": 20.0,
        "critical_high": 60.0,
        "ranges": {
            "adult_male": (40.0, 52.0, "Adult Male: 40.0 - 52.0 %"),
            "adult_female": (36.0, 46.0, "Adult Female: 36.0 - 46.0 %"),
            "default": (36.0, 52.0, "General Adult: 36.0 - 52.0 %"),
        },
    },
    "Serum Creatinine": {
        "aliases": ["serum creatinine", "creatinine", "s. creatinine", "s creatinine"],
        "unit": "mg/dL",
        "allowed_units": ["mg/dl", "umol/l", "mg/100ml"],
        "plausible_min": 0.1,
        "plausible_max": 25.0,
        "critical_low": None,
        "critical_high": 5.0,
        "ranges": {
            "pediatric": (0.3, 0.7, "Pediatric (<12y): 0.3 - 0.7 mg/dL"),
            "adult_male": (0.7, 1.3, "Adult Male: 0.7 - 1.3 mg/dL"),
            "adult_female": (0.6, 1.1, "Adult Female: 0.6 - 1.1 mg/dL"),
            "default": (0.6, 1.3, "General Adult: 0.6 - 1.3 mg/dL"),
        },
    },
    "Potassium, Serum": {
        "aliases": ["potassium", "serum potassium", "k+"],
        "unit": "mmol/L",
        "allowed_units": ["mmol/l", "meq/l"],
        "plausible_min": 1.0,
        "plausible_max": 10.0,
        "critical_low": 2.8,
        "critical_high": 6.2,
        "ranges": {
            "default": (3.5, 5.0, "Standard Adult: 3.5 - 5.0 mmol/L"),
        },
    },
    "Sodium, Serum": {
        "aliases": ["sodium", "serum sodium", "na+"],
        "unit": "mmol/L",
        "allowed_units": ["mmol/l", "meq/l"],
        "plausible_min": 90.0,
        "plausible_max": 190.0,
        "critical_low": 120.0,
        "critical_high": 160.0,
        "ranges": {
            "default": (135.0, 145.0, "Standard Adult: 135 - 145 mmol/L"),
        },
    },
}

CORE_BLOOD_PANEL_TESTS = [
    "Hemoglobin",
    "Blood Glucose (Fasting)",
    "Total Cholesterol",
    "RBC Count",
    "WBC Count",
    "Platelet Count",
]


def canonicalize_blood_test_name(raw_name: str) -> str:
    """Maps test label variations (e.g., Haemoglobin / Hb, FBS, TLC) to canonical test key."""
    if not raw_name:
        return "Unknown Test"
    cleaned = raw_name.strip().lower()
    # Prioritized specific matches before broad substrings
    for test_key, cfg in BLOOD_TEST_STANDARDS.items():
        if cleaned == test_key.lower() or cleaned in cfg["aliases"]:
            return test_key
    for test_key, cfg in BLOOD_TEST_STANDARDS.items():
        if test_key == "Blood Glucose (Fasting)" and ("post" in cleaned or "pp" in cleaned):
            continue
        if test_key == "Total Cholesterol" and ("hdl" in cleaned or "ldl" in cleaned):
            continue
        if test_key == "Hemoglobin" and ("a1c" in cleaned or "glycat" in cleaned or "glycosyl" in cleaned):
            continue
        if any(len(alias) >= 3 and alias in cleaned for alias in cfg["aliases"]):
            return test_key
    return raw_name.strip()


def _parse_numeric_value(val_str: Optional[str]) -> Optional[float]:
    if val_str is None:
        return None
    s = str(val_str).strip()
    if not s or s.lower() in ("n/a", "na", "none", "pending", "—", "-"):
        return None
    # Strip thousands commas like 185,000 or 2,40,000
    s_clean = re.sub(r"(?<=\d),(?=\d)", "", s)
    m = re.search(r"[-+]?\d*\.?\d+", s_clean)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _parse_printed_reference_range(ref_str: Optional[str]) -> Optional[Tuple[float, float]]:
    if not ref_str:
        return None
    s = re.sub(r"(?<=\d),(?=\d)", "", str(ref_str).strip())
    m = re.search(r"(\d+(?:\.\d+)?)\s*[-–—to]+\s*(\d+(?:\.\d+)?)", s, re.IGNORECASE)
    if m:
        low, high = float(m.group(1)), float(m.group(2))
        if low <= high:
            return (low, high)
    m_lt = re.search(r"(?:<|up\s*to|below)\s*(\d+(?:\.\d+)?)", s, re.IGNORECASE)
    if m_lt:
        return (0.0, float(m_lt.group(1)))
    m_gt = re.search(r"(?:>|above)\s*(\d+(?:\.\d+)?)", s, re.IGNORECASE)
    if m_gt:
        return (float(m_gt.group(1)), 1e9)
    return None


def resolve_validated_patient_demographics(
    patient: Optional[Patient],
    doc: Optional[MedicalDocument] = None,
    fields: Optional[List[ExtractedField]] = None,
) -> Dict[str, Any]:
    """
    Resolves validated age and sex from Patient profile or structured report text.
    Only marks age/sex as validated when explicitly verified in bounds (age 0..120, sex Male/Female).
    """
    age_years: Optional[int] = None
    sex: Optional[str] = None
    source = "unvalidated_default"

    if patient:
        if patient.date_of_birth:
            today = date.today()
            calc_age = today.year - patient.date_of_birth.year - (
                (today.month, today.day) < (patient.date_of_birth.month, patient.date_of_birth.day)
            )
            if 0 <= calc_age <= 120:
                age_years = calc_age
                source = "patient_profile"
        if patient.gender:
            g = patient.gender.strip().lower()
            if g in ("male", "m"):
                sex = "Male"
                source = "patient_profile"
            elif g in ("female", "f"):
                sex = "Female"
                source = "patient_profile"

    # Supplement from document extracted text if missing on patient profile
    raw_text = (doc.extracted_text_raw or "") if doc else ""
    if raw_text:
        if age_years is None:
            age_m = re.search(r"\b(?:Age|Age/Sex|Age\s*/\s*Gender)\s*[:\-]?\s*(\d{1,3})\s*(?:Yrs?|Years?|Y)?\b", raw_text, re.IGNORECASE)
            if age_m:
                cand_age = int(age_m.group(1))
                if 0 <= cand_age <= 120:
                    age_years = cand_age
                    source = "validated_report_text" if source == "unvalidated_default" else source
        if sex is None:
            sex_m = re.search(r"\b(?:Sex|Gender|Age/Sex)\s*[:\-]?\s*(?:\d+\s*/\s*)?(Male|Female)\b", raw_text, re.IGNORECASE)
            if sex_m:
                sex = sex_m.group(1).capitalize()
                source = "validated_report_text" if source == "unvalidated_default" else source

    cohort = "default"
    if age_years is not None and age_years < 12:
        cohort = "pediatric"
    elif sex == "Male":
        cohort = "adult_male"
    elif sex == "Female":
        cohort = "adult_female"

    return {
        "age_years": age_years,
        "sex": sex,
        "cohort": cohort,
        "demographics_validated": (age_years is not None or sex is not None),
        "validation_source": source,
    }


def get_validated_reference_range(test_key: str, cohort: str = "default") -> Tuple[Optional[float], Optional[float], str, str]:
    """
    Returns (low, high, label, range_source) for a test using validated age/sex cohort where available.
    """
    cfg = BLOOD_TEST_STANDARDS.get(test_key)
    if not cfg:
        return None, None, "", "unconfigured"
    ranges = cfg.get("ranges", {})
    if cohort in ranges:
        low, high, lbl = ranges[cohort]
        return low, high, lbl, f"validated_{cohort}"
    low, high, lbl = ranges["default"]
    return low, high, lbl, "general_adult_fallback"


def check_unit_consistency(test_key: str, reported_unit: Optional[str]) -> Dict[str, Any]:
    """Validates whether the reported test unit matches expected clinical measurement units."""
    cfg = BLOOD_TEST_STANDARDS.get(test_key)
    rep = (reported_unit or "").strip()
    if not cfg:
        return {"is_consistent": True, "expected_unit": rep, "reported_unit": rep, "note": "Unconfigured unit check"}

    expected = cfg["unit"]
    if not rep:
        return {
            "is_consistent": True,
            "expected_unit": expected,
            "reported_unit": "",
            "note": f"Unit omitted; assuming standard {expected}.",
        }

    rep_norm = rep.lower().replace(" ", "").replace(".", "")
    allowed_norm = {u.lower().replace(" ", "").replace(".", "") for u in [expected] + cfg.get("allowed_units", [])}
    is_ok = rep_norm in allowed_norm
    return {
        "is_consistent": is_ok,
        "expected_unit": expected,
        "reported_unit": rep,
        "note": "Unit matches clinical standard." if is_ok else f"Unit mismatch: reported '{rep}', expected '{expected}'. Data-quality review advised.",
    }


def dispatch_critical_lab_notifications(doc: MedicalDocument, critical_findings: List[Dict[str, Any]]) -> int:
    """
    Dispatches Notification rows (category='critical_lab_result') to patient/uploader and active clinical staff
    when critical/panic laboratory values are identified. Avoids duplicate notifications for the same document.
    """
    if not critical_findings or not doc:
        return 0

    existing = Notification.query.filter_by(
        category="critical_lab_result",
        link_url=f"/test-analysis/{doc.document_id}",
    ).first()
    if existing:
        return 0

    summary_lines = "; ".join(f"{item['canonical_name']}: {item['value_display']} ({item['status']})" for item in critical_findings[:4])
    title = f"Critical Lab Alert: Doc #{doc.document_id}"
    message = (
        f"Critical laboratory result(s) detected in '{doc.original_filename}': {summary_lines}. "
        f"Prompt clinical review is recommended. ({NON_FRAUD_CLINICAL_DISCLAIMER})"
    )

    recipient_ids = set()
    if doc.uploader_id:
        recipient_ids.add(doc.uploader_id)
    if doc.patient and doc.patient.user_id:
        recipient_ids.add(doc.patient.user_id)

    try:
        clinicians = User.query.filter(
            User.role.in_(["admin", "reviewer", "doctor", "hospital_staff", "lab_staff"]),
            User.is_active == True,
        ).all()
        for c in clinicians:
            recipient_ids.add(c.user_id)
    except Exception:
        pass

    created = 0
    for uid in recipient_ids:
        db.session.add(Notification(
            user_id=uid,
            title=title,
            message=message,
            category="critical_lab_result",
            is_read=False,
            link_url=f"/test-analysis/{doc.document_id}",
            created_at=datetime.utcnow(),
        ))
        created += 1

    if created:
        db.session.commit()
    return created


def analyze_document_blood_tests(doc_id: int, notify_critical: bool = True) -> Dict[str, Any]:
    """
    Executes comprehensive clinical blood test analysis on a MedicalDocument:
    - Evaluates Haemoglobin, Blood Glucose, Total Cholesterol, RBC, WBC, Platelets, etc.
    - Uses age & sex validated reference ranges where available (else general adult fallback)
    - Validates printed vs clinical reference intervals and unit consistency
    - Flags unusual / critical values strictly as clinical or data-quality flags (never fraud proof)
    - Compares current vs previous report for longitudinal blood panel changes
    - Dispatches critical lab notifications when panic thresholds are crossed
    """
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        raise ValueError(f"Document #{doc_id} not found.")

    patient = Patient.query.get(doc.patient_id) if doc.patient_id else None
    fields = ExtractedField.query.filter_by(document_id=doc.document_id).order_by(ExtractedField.field_id.asc()).all()
    demographics = resolve_validated_patient_demographics(patient, doc, fields)

    test_fields = [f for f in fields if (f.field_category or "").lower() in ("lab_test", "all_tests")]
    # Prefer lab_test over duplicate all_tests for same canonical key
    seen_canonical = {}
    ordered_fields = sorted(test_fields, key=lambda x: (0 if x.field_category == "lab_test" else 1, x.field_id))
    for f in ordered_fields:
        val_raw = f.display_value
        if _parse_numeric_value(val_raw) is None:
            continue
        cname = canonicalize_blood_test_name(f.field_label or f.field_name)
        if cname not in seen_canonical:
            seen_canonical[cname] = f

    analyzed_tests: List[Dict[str, Any]] = []
    critical_alerts: List[Dict[str, Any]] = []
    unusual_flags: List[Dict[str, Any]] = []
    unit_issues: List[Dict[str, Any]] = []

    for cname, f in seen_canonical.items():
        val_raw = f.display_value or ""
        num_val = _parse_numeric_value(val_raw)
        cfg = BLOOD_TEST_STANDARDS.get(cname)

        unit_chk = check_unit_consistency(cname, f.unit)
        val_low, val_high, cohort_label, range_src = get_validated_reference_range(cname, demographics["cohort"])
        printed_bounds = _parse_printed_reference_range(f.reference_range)

        # Evaluate status against validated bounds (or printed bounds if unconfigured)
        eff_low = val_low if val_low is not None else (printed_bounds[0] if printed_bounds else None)
        eff_high = val_high if val_high is not None else (printed_bounds[1] if printed_bounds else None)

        status = "Normal"
        flag_category = "normal"
        explanation = "Within validated reference interval."

        if not unit_chk["is_consistent"]:
            unit_issues.append({"test": cname, "note": unit_chk["note"]})
            status = "Unit Mismatch"
            flag_category = "data_quality_flag"
            explanation = unit_chk["note"]
        elif cfg and num_val is not None and (num_val < cfg["plausible_min"] or num_val > cfg["plausible_max"]):
            status = "Implausible / Data Quality Flag"
            flag_category = "data_quality_flag"
            explanation = (
                f"Value {num_val} {f.unit or cfg['unit']} falls outside biological plausibility "
                f"({cfg['plausible_min']} - {cfg['plausible_max']}); inspect for OCR decimal shift or lab typo."
            )
        elif cfg and num_val is not None and (
            (cfg.get("critical_low") is not None and num_val <= cfg["critical_low"])
            or (cfg.get("critical_high") is not None and num_val >= cfg["critical_high"])
        ):
            direction = "Critical Low" if (cfg.get("critical_low") is not None and num_val <= cfg["critical_low"]) else "Critical High"
            status = direction
            flag_category = "critical_panic_alert"
            explanation = f"{cname} reached panic threshold ({num_val} {f.unit or cfg['unit']}). Urgent clinician notification required."
        elif eff_low is not None and eff_high is not None and num_val is not None:
            if num_val < eff_low:
                status = "Low"
                flag_category = "clinical_alert"
                explanation = f"Below reference interval ({eff_low} - {eff_high})."
            elif num_val > eff_high:
                status = "High"
                flag_category = "clinical_alert"
                explanation = f"Above reference interval ({eff_low} - {eff_high})."

        item = {
            "field_id": f.field_id,
            "canonical_name": cname,
            "label": f.field_label or cname,
            "value": num_val,
            "value_display": f"{val_raw} {f.unit or ''}".strip(),
            "unit": f.unit or (cfg["unit"] if cfg else ""),
            "unit_consistent": unit_chk["is_consistent"],
            "unit_note": unit_chk["note"],
            "printed_reference_range": f.reference_range or "—",
            "validated_reference_range": cohort_label or (f.reference_range or "—"),
            "range_source": range_src,
            "status": status,
            "flag_category": flag_category,
            "is_fraud_proof": False,
            "explanation": explanation,
        }
        analyzed_tests.append(item)

        if flag_category == "critical_panic_alert":
            critical_alerts.append(item)
            unusual_flags.append(item)
        elif flag_category in ("clinical_alert", "data_quality_flag"):
            unusual_flags.append(item)

    # Dispatch notifications for critical lab findings
    notifications_sent = 0
    if notify_critical and critical_alerts:
        notifications_sent = dispatch_critical_lab_notifications(doc, critical_alerts)

    # Previous vs Current Core Blood Panel Comparison
    prev_doc = (
        MedicalDocument.query.filter(
            MedicalDocument.patient_id == doc.patient_id,
            MedicalDocument.document_id != doc.document_id,
            MedicalDocument.upload_timestamp <= (doc.upload_timestamp or datetime.utcnow()),
        )
        .order_by(MedicalDocument.upload_timestamp.desc(), MedicalDocument.document_id.desc())
        .first()
    )

    prev_map = {}
    if prev_doc:
        for pf in ExtractedField.query.filter_by(document_id=prev_doc.document_id).all():
            if (pf.field_category or "").lower() in ("lab_test", "all_tests"):
                p_num = _parse_numeric_value(pf.display_value)
                if p_num is not None:
                    pc = canonicalize_blood_test_name(pf.field_label or pf.field_name)
                    if pc not in prev_map:
                        prev_map[pc] = (p_num, pf)

    panel_comparison = []
    cur_map = {t["canonical_name"]: t for t in analyzed_tests}
    for test_name in CORE_BLOOD_PANEL_TESTS + [k for k in cur_map if k not in CORE_BLOOD_PANEL_TESTS]:
        cur_item = cur_map.get(test_name)
        prev_entry = prev_map.get(test_name)
        if not cur_item and not prev_entry:
            continue
        cur_val = cur_item["value"] if cur_item else None
        prev_val = prev_entry[0] if prev_entry else None
        delta = round(cur_val - prev_val, 2) if (cur_val is not None and prev_val is not None) else None
        pct_change = round(((cur_val - prev_val) / abs(prev_val)) * 100.0, 1) if (delta is not None and prev_val != 0) else None
        panel_comparison.append({
            "test_name": test_name,
            "current_value": cur_val,
            "current_unit": cur_item["unit"] if cur_item else "",
            "previous_value": prev_val,
            "previous_unit": (prev_entry[1].unit or "") if prev_entry else "",
            "delta": delta,
            "pct_change": pct_change,
            "status": cur_item["status"] if cur_item else "Baseline Only",
            "validated_range": cur_item["validated_reference_range"] if cur_item else "—",
        })

    return {
        "document_id": doc.document_id,
        "patient_id": doc.patient_id,
        "previous_document_id": prev_doc.document_id if prev_doc else None,
        "demographics": demographics,
        "analyzed_tests": analyzed_tests,
        "critical_alerts": critical_alerts,
        "unusual_flags": unusual_flags,
        "unit_issues": unit_issues,
        "panel_comparison": panel_comparison,
        "notifications_sent": notifications_sent,
        "non_fraud_disclaimer": NON_FRAUD_CLINICAL_DISCLAIMER,
    }
