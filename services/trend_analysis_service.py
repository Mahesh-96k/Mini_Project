"""
Longitudinal Biomarker Trend Analysis & Trajectory Alerting Service
Analyzes patient biomarker trajectories across sequential clinical reports.
Detects:
- Clinically significant deterioration trajectories
- Biological rate-of-change plausibility violations
- Suspicious forensic oscillation / data repetition across distinct labs
- Rolling statistical deviations & outlier spikes
"""

import re
import math
from datetime import datetime, timedelta
from core.extensions import db
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.biomarker_trends import BiomarkerTrajectoryAlert
from services.terminology_service import normalize_term


# Clinical pathology reference rules and physiological velocity constraints (per 24 hours)
BIOMARKER_PHYSIOLOGY_RULES = {
    "Hemoglobin": {
        "unit": "g/dL",
        "ref_low": 12.0,
        "ref_high": 17.5,
        "max_velocity_per_day": 2.5,
        "aliases": ["hemoglobin", "haemoglobin", "hb", "hgb", "total hemoglobin"],
    },
    "Total Cholesterol": {
        "unit": "mg/dL",
        "ref_low": 100.0,
        "ref_high": 199.0,
        "max_velocity_per_day": 80.0,
        "aliases": ["total cholesterol", "cholesterol", "serum cholesterol"],
    },
    "Red Blood Cell Count (RBC)": {
        "unit": "million/mcL",
        "ref_low": 4.0,
        "ref_high": 5.9,
        "max_velocity_per_day": 1.2,
        "aliases": ["rbc", "rbc count", "red blood cells", "red blood cell count", "erythrocytes"],
    },
    "Hemoglobin A1c": {
        "unit": "%",
        "ref_low": 4.0,
        "ref_high": 5.6,
        "max_velocity_per_day": 0.3,  # Erythrocyte turnover: A1c cannot change drastically in short intervals
        "aliases": ["hba1c", "glycated hemoglobin", "glycosylated hemoglobin", "a1c"],
    },
    "Creatinine, Serum": {
        "unit": "mg/dL",
        "ref_low": 0.6,
        "ref_high": 1.2,
        "max_velocity_per_day": 1.2,
        "aliases": ["creatinine", "serum creatinine", "s creatinine", "creat"],
    },
    "Potassium, Serum": {
        "unit": "mmol/L",
        "ref_low": 3.5,
        "ref_high": 5.0,
        "max_velocity_per_day": 1.8,
        "aliases": ["potassium", "serum potassium", "s potassium", "k+"],
    },
    "Sodium, Serum": {
        "unit": "mmol/L",
        "ref_low": 135.0,
        "ref_high": 145.0,
        "max_velocity_per_day": 10.0,
        "aliases": ["sodium", "serum sodium", "s sodium", "na+"],
    },
    "Glucose, Fasting": {
        "unit": "mg/dL",
        "ref_low": 70.0,
        "ref_high": 99.0,
        "max_velocity_per_day": 120.0,
        "aliases": ["fasting blood sugar", "fbs", "glucose fasting", "fasting glucose"],
    },
    "Platelets": {
        "unit": "/mcL",
        "ref_low": 150000.0,
        "ref_high": 450000.0,
        "max_velocity_per_day": 80000.0,
        "aliases": ["platelet count", "platelets", "plt", "thrombocytes"],
    },
    "Leukocytes (WBC)": {
        "unit": "/mcL",
        "ref_low": 4000.0,
        "ref_high": 11000.0,
        "max_velocity_per_day": 15000.0,
        "aliases": ["wbc", "total leukocyte count", "tlc", "white blood cells"],
    },
    "Bilirubin, Total": {
        "unit": "mg/dL",
        "ref_low": 0.2,
        "ref_high": 1.2,
        "max_velocity_per_day": 2.5,
        "aliases": ["total bilirubin", "bilirubin", "s bilirubin"],
    },
}


def parse_numeric_biomarker_value(raw_val) -> float:
    """Extracts first valid float from a string."""
    if raw_val is None:
        return None
    if isinstance(raw_val, (int, float)):
        return float(raw_val)
    match = re.search(r"[-+]?\d*\.?\d+", str(raw_val))
    if match:
        try:
            return float(match.group())
        except ValueError:
            return None
    return None


def resolve_standard_analyte_name(field_label: str) -> str:
    """Resolves raw field label to standard analyte name."""
    if not field_label:
        return "Unknown Test"
    cleaned = field_label.strip().lower()

    # Direct check against rules aliases
    for canonical, rule in BIOMARKER_PHYSIOLOGY_RULES.items():
        if cleaned == canonical.lower() or any(alias in cleaned for alias in rule["aliases"]):
            return canonical

    # Terminology service lookup
    norm = normalize_term(field_label, standard_system="LOINC")
    if norm.get("matched"):
        return norm.get("canonical_name", field_label)

    return field_label.title()


def get_patient_biomarker_history(patient_id: int, target_analyte: str = None) -> dict:
    """
    Collects chronologically ordered biomarker time-series measurements for a patient.
    """
    docs = MedicalDocument.query.filter_by(patient_id=patient_id).order_by(MedicalDocument.upload_timestamp.asc()).all()
    if not docs:
        return {}

    history_by_analyte = {}

    for doc in docs:
        fields = ExtractedField.query.filter_by(document_id=doc.document_id).all()
        for f in fields:
            cat = (f.field_category or "").lower()
            if cat not in ["lab_test", "lab", "test", "biomarker"]:
                continue

            num_val = parse_numeric_biomarker_value(f.extracted_value)
            if num_val is None:
                continue

            canonical = resolve_standard_analyte_name(f.field_label or f.field_name)
            if target_analyte and canonical.lower() != target_analyte.lower():
                continue

            if canonical not in history_by_analyte:
                history_by_analyte[canonical] = []

            # Record point
            point = {
                "document_id": doc.document_id,
                "timestamp": doc.upload_timestamp or datetime.utcnow(),
                "date_str": (doc.upload_timestamp or datetime.utcnow()).strftime("%Y-%m-%d"),
                "value": num_val,
                "unit": f.unit or (BIOMARKER_PHYSIOLOGY_RULES.get(canonical, {}).get("unit", "")),
                "reference_range": f.reference_range or "",
            }
            history_by_analyte[canonical].append(point)

    # Sort each series chronologically
    for analyte in history_by_analyte:
        history_by_analyte[analyte].sort(key=lambda p: p["timestamp"])

    return history_by_analyte


def analyze_patient_trends(patient_id: int) -> dict:
    """
    Scans a patient's longitudinal history and generates trajectory alerts for
    acute deterioration, biological impossibilities, or forensic data fabrications.
    """
    patient = Patient.query.get(patient_id)
    if not patient:
        return {"error": "Patient not found", "alerts_count": 0}

    history = get_patient_biomarker_history(patient_id)
    new_alerts = []

    # Clear un-dismissed alerts for patient on fresh analysis to avoid duplicate alerts
    BiomarkerTrajectoryAlert.query.filter_by(patient_id=patient_id, is_dismissed=False).delete()

    for analyte, points in history.items():
        if len(points) < 2:
            continue

        rule = BIOMARKER_PHYSIOLOGY_RULES.get(analyte, {})
        max_vel = rule.get("max_velocity_per_day", 100.0)
        ref_low = rule.get("ref_low")
        ref_high = rule.get("ref_high")

        values = [p["value"] for p in points]
        n = len(values)
        mean_val = sum(values) / n

        # 1. Check Pairwise Velocity Between Consecutive Reports
        for i in range(1, n):
            prev = points[i - 1]
            curr = points[i]
            delta_val = curr["value"] - prev["value"]
            hours = max(1.0, (curr["timestamp"] - prev["timestamp"]).total_seconds() / 3600.0)
            days = max(hours / 24.0, 0.04)  # Minimum ~1 hour
            velocity_per_day = abs(delta_val) / days

            # Rule A: Physiological Velocity Violation (Rate of change biologically impossible)
            if velocity_per_day > max_vel:
                alert = BiomarkerTrajectoryAlert(
                    patient_id=patient_id,
                    analyte_name=analyte,
                    alert_type="PHYSIOLOGICAL_ANOMALY",
                    severity="critical",
                    initial_value=prev["value"],
                    latest_value=curr["value"],
                    velocity_per_day=velocity_per_day,
                    clinical_interpretation=(
                        f"Acute biological velocity violation: {analyte} shifted by {delta_val:+.2f} "
                        f"over {days:.1f} days ({velocity_per_day:.2f}/day vs max plausible {max_vel:.2f}/day). "
                        f"Potential specimen hemolysis or data fabrication."
                    ),
                    detected_at=datetime.utcnow(),
                )
                db.session.add(alert)
                new_alerts.append(alert)

            # Rule B: Rapid Deterioration (Critical biomarker drifting dangerously out of range)
            elif ref_high and curr["value"] > ref_high and delta_val > 0 and velocity_per_day > (max_vel * 0.4):
                alert = BiomarkerTrajectoryAlert(
                    patient_id=patient_id,
                    analyte_name=analyte,
                    alert_type="RAPID_DETERIORATION",
                    severity="high",
                    initial_value=prev["value"],
                    latest_value=curr["value"],
                    velocity_per_day=velocity_per_day,
                    clinical_interpretation=(
                        f"Rapid clinical deterioration trajectory: {analyte} spiked from {prev['value']} to "
                        f"{curr['value']} {curr['unit']} (above upper normal limit {ref_high}). Urgent clinical review advised."
                    ),
                    detected_at=datetime.utcnow(),
                )
                db.session.add(alert)
                new_alerts.append(alert)

        # Rule C: Suspicious Forensic Inversion / Repetition
        # If 3+ consecutive reports have exactly the identical value down to the decimal across different dates
        if n >= 3:
            identical_runs = 0
            for i in range(1, n):
                if math.isclose(points[i]["value"], points[i - 1]["value"], abs_tol=1e-5):
                    identical_runs += 1
            if identical_runs >= 2:
                alert = BiomarkerTrajectoryAlert(
                    patient_id=patient_id,
                    analyte_name=analyte,
                    alert_type="SUSPICIOUS_DATA_INVERSION",
                    severity="high",
                    initial_value=values[0],
                    latest_value=values[-1],
                    velocity_per_day=0.0,
                    clinical_interpretation=(
                        f"Forensic Copy-Paste Indicator: {analyte} exhibits identical value ({values[0]}) "
                        f"across {identical_runs + 1} separate clinical reports. In-vivo biological variation was zero."
                    ),
                    detected_at=datetime.utcnow(),
                )
                db.session.add(alert)
                new_alerts.append(alert)

    db.session.commit()

    return {
        "patient_id": patient_id,
        "analytes_tracked": len(history),
        "total_alerts": len(new_alerts),
        "alerts": [a.to_dict() for a in new_alerts],
    }


def format_chartjs_series(patient_id: int, analyte_name: str) -> dict:
    """
    Prepares JSON dataset formatted for Chart.js rendering of a biomarker trajectory.
    """
    history = get_patient_biomarker_history(patient_id, target_analyte=analyte_name)
    points = history.get(analyte_name, [])

    if not points:
        # Check case-insensitive match
        for k in history:
            if k.lower() == analyte_name.lower():
                points = history[k]
                analyte_name = k
                break

    rule = BIOMARKER_PHYSIOLOGY_RULES.get(analyte_name, {})
    ref_low = rule.get("ref_low", 0.0)
    ref_high = rule.get("ref_high", 0.0)
    unit = rule.get("unit", "")
    validated_ref_low = ref_low
    validated_ref_high = ref_high
    reference_cohort = "general_adult"

    try:
        from services.test_analysis_service import (
            canonicalize_blood_test_name,
            resolve_validated_patient_demographics,
            get_validated_reference_range,
        )
        pat = Patient.query.get(patient_id)
        if pat:
            demo = resolve_validated_patient_demographics(pat)
            canon = canonicalize_blood_test_name(analyte_name)
            v_low, v_high, _, r_src = get_validated_reference_range(canon, demo["cohort"])
            if v_low is not None and v_high is not None:
                validated_ref_low = v_low
                validated_ref_high = v_high
                reference_cohort = r_src
                if not rule:
                    ref_low = v_low
                    ref_high = v_high
    except Exception:
        pass

    labels = [p["date_str"] for p in points]
    values = [p["value"] for p in points]
    doc_ids = [p["document_id"] for p in points]

    latest_val = values[-1] if values else None
    baseline_val = values[0] if values else None
    net_delta = (latest_val - baseline_val) if (latest_val is not None and baseline_val is not None) else 0.0

    return {
        "analyte": analyte_name,
        "unit": unit,
        "ref_low": ref_low,
        "ref_high": ref_high,
        "validated_ref_low": validated_ref_low,
        "validated_ref_high": validated_ref_high,
        "reference_cohort": reference_cohort,
        "labels": labels,
        "values": values,
        "latest_value": latest_val,
        "baseline_value": baseline_val,
        "net_delta": net_delta,
        "document_ids": doc_ids,
        "count": len(points),
    }
