import re
import logging
from datetime import datetime
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField

logger = logging.getLogger(__name__)


# Canonical test name normalizer mapping
CANONICAL_TEST_MAP = {
    "glucose": "Fasting Blood Sugar",
    "fasting glucose": "Fasting Blood Sugar",
    "fasting blood sugar": "Fasting Blood Sugar",
    "fbs": "Fasting Blood Sugar",
    "blood sugar": "Fasting Blood Sugar",
    "hba1c": "HbA1c (Glycated Hemoglobin)",
    "glycated hemoglobin": "HbA1c (Glycated Hemoglobin)",
    "hemoglobin": "Hemoglobin (Hb)",
    "haemoglobin": "Hemoglobin (Hb)",
    "hb": "Hemoglobin (Hb)",
    "blood glucose": "Fasting Blood Sugar",
    "cholesterol": "Total Cholesterol",
    "total cholesterol": "Total Cholesterol",
    "platelets": "Platelet Count",
    "platelet count": "Platelet Count",
    "rbc": "Red Blood Cell Count (RBC)",
    "red blood cells": "Red Blood Cell Count (RBC)",
    "wbc": "White Blood Cell Count (WBC)",
    "white blood cells": "White Blood Cell Count (WBC)",
    "creatinine": "Serum Creatinine",
    "serum creatinine": "Serum Creatinine",
    "blood urea": "Blood Urea Nitrogen (BUN)",
    "bun": "Blood Urea Nitrogen (BUN)",
}


def normalize_test_name(raw_name: str) -> str:
    if not raw_name:
        return "Unknown Test"
    cleaned = raw_name.strip().lower()
    for pattern, canonical in CANONICAL_TEST_MAP.items():
        if pattern in cleaned:
            return canonical
    return raw_name.strip().title()


def extract_numeric_value(val_str: str):
    """Safely extracts a float value from an extracted string (e.g. '95 mg/dL' -> 95.0)."""
    if not val_str:
        return None
    match = re.search(r"[-+]?\d*\.?\d+", val_str)
    if match:
        try:
            return float(match.group(0))
        except ValueError:
            return None
    return None


def check_patient_access(patient_id: int, user_id: int, user_role: str) -> bool:
    """
    Enforces privacy access control for patient health records:
    - Admin, Reviewer, and Clinical/Hospital/Lab staff can access all patient histories.
    - Patient users can only access their own linked patient profile.
    """
    if user_role in ("admin", "reviewer", "hospital_staff", "lab_staff"):
        return True

    patient = Patient.query.filter_by(patient_id=patient_id).first()
    if patient and patient.user_id == user_id:
        return True

    return False


def parse_clinical_report_date(date_str: str):
    """Parses multi-format clinical report dates for chronological Report Date Timeline ordering."""
    if not date_str:
        return None
    cleaned = date_str.strip()
    formats = (
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
        "%d/%m/%Y", "%d-%m-%Y",
        "%d %b %Y", "%d-%b-%Y", "%d %B %Y",
        "%b %d, %Y", "%B %d, %Y", "%Y/%m/%d",
    )
    for fmt in formats:
        try:
            return datetime.strptime(cleaned[:19] if len(cleaned) >= 19 and " " in cleaned and ":" in cleaned else cleaned[:10] if fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d") else cleaned, fmt)
        except Exception:
            continue
    return None


def get_patient_timeline(patient_id: int, event_type: str = None, date_from: datetime = None, date_to: datetime = None):
    """
    Aggregates a patient's complete longitudinal medical history into a unified chronological timeline:
    - Lab test reports with findings & verification status
    - Prescriptions and medications
    - Clinical diagnoses
    - Billing and discharge summaries
    """
    patient = Patient.query.get(patient_id)
    if not patient:
        return None

    query = MedicalDocument.query.filter_by(patient_id=patient.patient_id)

    if event_type and event_type.lower() != "all":
        query = query.filter_by(document_type=event_type.lower())

    if date_from:
        query = query.filter(MedicalDocument.upload_timestamp >= date_from)
    if date_to:
        query = query.filter(MedicalDocument.upload_timestamp <= date_to)

    docs = query.order_by(MedicalDocument.upload_timestamp.desc()).all()

    timeline_events = []
    for doc in docs:
        fields = doc.extracted_fields.all()

        # Categorize fields
        lab_items = [f for f in fields if f.field_category == "lab_test"]
        rx_items = [f for f in fields if f.field_category == "prescription"]
        dx_items = [f for f in fields if f.field_category == "diagnosis"]
        doctor_fields = [f.display_value for f in fields if f.field_category == "doctor"]
        hospital_fields = [f.display_value for f in fields if f.field_category == "hospital"]
        date_fields = [f.display_value for f in fields if f.field_category == "date"]

        event_date = doc.upload_timestamp
        report_date_str = doc.report_date or (date_fields[0] if date_fields else None)
        if report_date_str:
            parsed_dt = parse_clinical_report_date(report_date_str)
            if parsed_dt:
                event_date = parsed_dt

        timeline_events.append({
            "event_id": f"DOC-{doc.document_id}",
            "document_id": doc.document_id,
            "document_type": doc.document_type,
            "filename": doc.original_filename,
            "event_date": event_date,
            "report_date_str": report_date_str or (doc.upload_timestamp.strftime("%Y-%m-%d") if doc.upload_timestamp else ""),
            "upload_timestamp": doc.upload_timestamp,
            "verification_status": doc.verification_status or "pending",
            "tamper_risk_level": doc.tamper_risk_level or "low",
            "tamper_risk_score": doc.tamper_risk_score or 0.0,
            "doctor": doctor_fields[0] if doctor_fields else "Attending Physician",
            "hospital": hospital_fields[0] if hospital_fields else "MediTrust Clinical Network",
            "lab_tests": [
                {
                    "label": f.field_label,
                    "value": f.display_value,
                    "unit": f.unit or "",
                    "range": f.reference_range or "",
                    "confidence": f.confidence,
                }
                for f in lab_items
            ],
            "prescriptions": [
                {
                    "label": f.field_label,
                    "value": f.display_value,
                }
                for f in rx_items
            ],
            "diagnoses": [
                {
                    "label": f.field_label,
                    "value": f.display_value,
                }
                for f in dx_items
            ],
            "summary": f"{doc.document_type.replace('_', ' ').capitalize()} uploaded on {doc.upload_timestamp.strftime('%d %b %Y')}",
        })

    # Sort newest first
    timeline_events.sort(key=lambda x: x["event_date"], reverse=True)
    return timeline_events


def get_patient_lab_trends(patient_id: int, target_test: str = None):
    """
    Computes chronological numerical trend time-series for all extracted laboratory tests.
    Used for Chart.js interactive longitudinal graphs and comparison analytics.
    """
    patient = Patient.query.get(patient_id)
    if not patient:
        return {}

    # Query all extracted lab test fields for this patient's documents
    fields = (
        ExtractedField.query.join(MedicalDocument)
        .filter(
            MedicalDocument.patient_id == patient.patient_id,
            ExtractedField.field_category == "lab_test",
        )
        .all()
    )

    trends_by_test = {}

    for f in fields:
        canonical_name = normalize_test_name(f.field_label or f.field_name)
        if target_test and target_test.lower() != "all" and target_test.lower() not in canonical_name.lower():
            continue

        raw_val = f.display_value
        num_val = extract_numeric_value(raw_val)
        if num_val is None:
            continue

        doc = f.document
        point_date = doc.upload_timestamp.strftime("%Y-%m-%d") if doc.upload_timestamp else "2026-01-01"

        if canonical_name not in trends_by_test:
            trends_by_test[canonical_name] = {
                "test_name": canonical_name,
                "unit": f.unit or "",
                "reference_range": f.reference_range or "",
                "data_points": [],
            }

        # Avoid duplicate points from same document for same test
        existing_doc_ids = [p["document_id"] for p in trends_by_test[canonical_name]["data_points"]]
        if doc.document_id not in existing_doc_ids:
            trends_by_test[canonical_name]["data_points"].append({
                "date": point_date,
                "value": num_val,
                "display_value": raw_val,
                "document_id": doc.document_id,
                "filename": doc.original_filename,
                "verification_status": doc.verification_status or "pending",
            })

    # Sort points chronologically (oldest to newest for graphing)
    for test_info in trends_by_test.values():
        test_info["data_points"].sort(key=lambda p: p["date"])

    return trends_by_test


def get_patient_prescriptions(patient_id: int):
    """
    Extracts structured prescription history for a patient across all prescriptions and summaries.
    """
    patient = Patient.query.get(patient_id)
    if not patient:
        return []

    docs = (
        MedicalDocument.query.filter_by(patient_id=patient.patient_id)
        .filter(MedicalDocument.document_type.in_(["prescription", "discharge_summary", "lab_report"]))
        .order_by(MedicalDocument.upload_timestamp.desc())
        .all()
    )

    prescriptions = []
    for doc in docs:
        rx_fields = doc.extracted_fields.filter_by(field_category="prescription").all()
        if rx_fields or doc.document_type == "prescription":
            doctor_f = doc.extracted_fields.filter_by(field_category="doctor").first()
            hospital_f = doc.extracted_fields.filter_by(field_category="hospital").first()
            date_f = doc.extracted_fields.filter_by(field_category="date").first()

            prescriptions.append({
                "document_id": doc.document_id,
                "filename": doc.original_filename,
                "date": date_f.display_value if date_f else doc.upload_timestamp.strftime("%Y-%m-%d"),
                "doctor": doctor_f.display_value if doctor_f else "Physician",
                "hospital": hospital_f.display_value if hospital_f else "Clinical Center",
                "medications": [f.display_value for f in rx_fields] if rx_fields else ["Prescription Details Attached"],
                "verification_status": doc.verification_status or "pending",
            })

    return prescriptions


def get_patient_diagnoses(patient_id: int):
    """
    Extracts structured diagnosis history for a patient.
    """
    patient = Patient.query.get(patient_id)
    if not patient:
        return []

    docs = (
        MedicalDocument.query.filter_by(patient_id=patient.patient_id)
        .order_by(MedicalDocument.upload_timestamp.desc())
        .all()
    )

    diagnoses = []
    for doc in docs:
        dx_fields = doc.extracted_fields.filter_by(field_category="diagnosis").all()
        if dx_fields or doc.document_type == "discharge_summary":
            doctor_f = doc.extracted_fields.filter_by(field_category="doctor").first()
            hospital_f = doc.extracted_fields.filter_by(field_category="hospital").first()
            date_f = doc.extracted_fields.filter_by(field_category="date").first()

            diagnoses.append({
                "document_id": doc.document_id,
                "filename": doc.original_filename,
                "date": date_f.display_value if date_f else doc.upload_timestamp.strftime("%Y-%m-%d"),
                "doctor": doctor_f.display_value if doctor_f else "Attending Physician",
                "hospital": hospital_f.display_value if hospital_f else "Healthcare Facility",
                "conditions": [f.display_value for f in dx_fields] if dx_fields else ["Clinical Assessment Record"],
                "verification_status": doc.verification_status or "pending",
            })

    return diagnoses


def check_patient_cross_report_consistency(patient_id: int) -> dict:
    """
    Validates consistency of Patient identity attributes (Name, PID/UHID) across all stored
    documents linked to the patient profile.
    """
    patient = Patient.query.get(patient_id)
    if not patient:
        return {"error": "Patient not found", "is_consistent": False, "discrepancies": []}

    docs = MedicalDocument.query.filter_by(patient_id=patient.patient_id).order_by(MedicalDocument.document_id.asc()).all()
    prof_name = (patient.full_name or "").strip().lower()
    prof_tokens = {t for t in re.split(r"\s+", prof_name) if len(t) >= 2}
    prof_pid = (patient.global_pid or "").strip().lower()

    discrepancies = []
    seen_names = set()
    seen_pids = set()

    for doc in docs:
        fields = doc.extracted_fields.all()
        for f in fields:
            val = (f.display_value or "").strip()
            if not val or val.lower() in ("n/a", "na", "none", "unknown"):
                continue
            if f.field_name == "patient_name":
                seen_names.add(val)
                val_tokens = {t for t in re.split(r"[^a-z]+", val.lower()) if len(t) >= 2}
                if prof_tokens and val_tokens and not prof_tokens.intersection(val_tokens):
                    discrepancies.append({
                        "document_id": doc.document_id,
                        "filename": doc.original_filename,
                        "field": "patient_name",
                        "expected": patient.full_name,
                        "found": val,
                        "severity": "high",
                        "message": f"Doc #{doc.document_id} name '{val}' does not match registered patient '{patient.full_name}'.",
                    })
            elif f.field_name == "patient_id":
                seen_pids.add(val)

    if len(seen_pids) > 1:
        discrepancies.append({
            "document_id": docs[-1].document_id if docs else None,
            "filename": docs[-1].original_filename if docs else "",
            "field": "patient_id",
            "expected": ", ".join(sorted(seen_pids)),
            "found": ", ".join(sorted(seen_pids)),
            "severity": "medium",
            "message": f"Multiple distinct Patient ID / UHID values found across patient reports: {', '.join(sorted(seen_pids))}.",
        })

    return {
        "patient_id": patient.patient_id,
        "global_pid": patient.global_pid,
        "patient_name": patient.full_name,
        "checked_documents": len(docs),
        "observed_names": sorted(seen_names),
        "observed_ids": sorted(seen_pids),
        "is_consistent": len(discrepancies) == 0,
        "discrepancy_count": len(discrepancies),
        "discrepancies": discrepancies,
    }
