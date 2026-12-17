import hashlib
import json
import uuid
from datetime import datetime
from core.extensions import db
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.user import User, AuditTrailLog
from models.abha_link import ABHAProfile
from models.qr_verification import DocumentDigitalCertificate
from models.healthcare_integration import ExternalSystemConnector, HealthcareExchangeRecord
from services.fhir_service import fhir_service
from services.consent_service import consent_service
from services.national_registry_service import registry_service
from services.terminology_service import tag_document_concepts


def ensure_integration_tables():
    ExternalSystemConnector.__table__.create(db.engine, checkfirst=True)
    HealthcareExchangeRecord.__table__.create(db.engine, checkfirst=True)


def seed_default_connectors():
    """Seeds benchmark trusted HIS, LIMS, and EHR connectors idempotently."""
    ensure_integration_tables()
    registry_service.seed_default_registries()

    if ExternalSystemConnector.query.count() == 0:
        defaults = [
            ExternalSystemConnector(
                connector_name="Apollo HIS Enterprise Gateway",
                system_type="HIS",
                facility_name="Apollo Care Hospital",
                registry_identifier="ROHINI-400001",
                endpoint_url="https://his.apollocare.example/fhir/r4",
                protocol="HL7_FHIR_R4",
                is_trusted=True,
                is_active=True,
            ),
            ExternalSystemConnector(
                connector_name="Apex NABL LIMS Bridge",
                system_type="LIMS",
                facility_name="Apex Diagnostic Center",
                registry_identifier="ROHINI-LAB-001",
                endpoint_url="https://lims.apexdiag.example/api/v2/observations",
                protocol="REST_LOINC_JSON",
                is_trusted=True,
                is_active=True,
            ),
            ExternalSystemConnector(
                connector_name="MediTrust Longitudinal EHR Repository",
                system_type="EHR",
                facility_name="MediTrust Unified Health Exchange",
                registry_identifier="ABDM-HIE-CM-01",
                endpoint_url="https://ehr.meditrust.example/r4/Patient",
                protocol="HL7_FHIR_R4",
                is_trusted=True,
                is_active=True,
            ),
        ]
        db.session.add_all(defaults)
        db.session.commit()


def _hash_payload(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def sync_his_encounter(
    patient_id: int,
    actor_user_id: int,
    direction: str = "INBOUND",
    payload: dict = None,
    document_id: int = None,
    connector_id: int = None,
) -> dict:
    """
    Hospital Information System (HIS) Integration:
    - INBOUND: Ingests ADT/encounter/discharge/billing summary from HIS, validates
      facility trust against National Registry, creates structured MedicalDocument + ExtractedFields.
    - OUTBOUND: Packages verified FHIR R4 Bundle + authenticity verification summary for HIS sync.
    """
    seed_default_connectors()
    patient = Patient.query.get(patient_id)
    if not patient:
        return {"success": False, "error": f"Patient #{patient_id} not found."}

    connector = (
        ExternalSystemConnector.query.get(connector_id)
        if connector_id
        else ExternalSystemConnector.query.filter_by(system_type="HIS", is_active=True).first()
    )
    payload = payload or {}
    direction = (direction or "INBOUND").strip().upper()

    if direction == "INBOUND":
        hospital_name = (payload.get("hospital_name") or (connector.facility_name if connector else "Apollo Care Hospital")).strip()
        rohini_id = (payload.get("rohini_id") or (connector.registry_identifier if connector else None))
        doctor_name = (payload.get("doctor_name") or "Dr. Rajesh Gupta").strip()
        diagnosis = (payload.get("diagnosis") or "Hypertension Management").strip()
        admission_date = (payload.get("admission_date") or datetime.utcnow().strftime("%Y-%m-%d")).strip()
        discharge_date = (payload.get("discharge_date") or admission_date).strip()
        billed_amount = str(payload.get("billed_amount", "0.00"))
        encounter_no = (payload.get("encounter_id") or f"HIS-{uuid.uuid4().hex[:8].upper()}").strip()

        reg_check = registry_service.verify_hospital(hospital_name=hospital_name, rohini_id=rohini_id)
        raw_text = (
            f"HIS Encounter Summary {encounter_no}\n"
            f"Hospital: {hospital_name}\nDoctor: {doctor_name}\n"
            f"Admission Date: {admission_date}\nDischarge Date: {discharge_date}\n"
            f"Diagnosis: {diagnosis}\nTotal Billed: {billed_amount}\n"
        )
        sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

        doc = MedicalDocument(
            patient_id=patient.patient_id,
            uploader_id=actor_user_id,
            document_type=payload.get("document_type", "discharge_summary"),
            original_filename=f"{encounter_no}_his_sync.json",
            stored_filename=f"{uuid.uuid4().hex}_his_sync.json",
            file_path="his_virtual_sync",
            file_size_bytes=len(raw_text.encode("utf-8")),
            mime_type="application/json",
            sha256_hash=sha,
            upload_status="uploaded",
            processing_status="extracted",
            ocr_method="HIS Connector API",
            average_confidence=1.0,
            extracted_text_raw=raw_text,
            report_number=encounter_no,
            report_date=discharge_date,
        )
        db.session.add(doc)
        db.session.flush()

        for cat, fname, flbl, val in [
            ("patient", "patient_name", "Patient Full Name", patient.full_name),
            ("hospital", "hospital_name", "Hospital", hospital_name),
            ("doctor", "doctor_name", "Attending Doctor", doctor_name),
            ("diagnosis", "diagnosis", "Primary Diagnosis", diagnosis),
            ("date", "report_date", "Discharge Date", discharge_date),
            ("report_info", "report_no", "Encounter ID", encounter_no),
        ]:
            db.session.add(ExtractedField(
                document_id=doc.document_id,
                field_category=cat,
                field_name=fname,
                field_label=flbl,
                extracted_value=val,
                confidence=1.0,
            ))
        db.session.commit()
        tag_document_concepts(doc.document_id)

        summary = {
            "encounter_id": encounter_no,
            "hospital_name": hospital_name,
            "registry_verified": bool(reg_check.get("matched") and reg_check.get("status") == "VERIFIED"),
            "diagnosis": diagnosis,
            "created_document_id": doc.document_id,
        }
        exch = HealthcareExchangeRecord(
            patient_id=patient.patient_id,
            document_id=doc.document_id,
            connector_id=connector.connector_id if connector else None,
            system_type="HIS",
            direction="INBOUND",
            protocol=connector.protocol if connector else "HL7_FHIR_R4",
            payload_sha256=_hash_payload(summary),
            status="COMPLETED",
            summary_json=summary,
            initiated_by=actor_user_id,
        )
        db.session.add(exch)
        db.session.add(AuditTrailLog(
            user_id=actor_user_id,
            action_type="HIS_INTEGRATION_SYNC",
            details=f"INBOUND HIS sync created Doc #{doc.document_id} ({encounter_no}) from '{hospital_name}'.",
            ip_address="127.0.0.1",
        ))
        db.session.commit()
        return {"success": True, "exchange": exch.to_dict(), "document_id": doc.document_id, "summary": summary}

    # OUTBOUND HIS export
    target_doc = (
        MedicalDocument.query.get(document_id)
        if document_id
        else MedicalDocument.query.filter_by(patient_id=patient.patient_id).order_by(MedicalDocument.upload_timestamp.desc()).first()
    )
    if not target_doc:
        return {"success": False, "error": "No medical document available for HIS outbound export."}

    fhir_res = fhir_service.generate_fhir_bundle(target_doc.document_id, user_id=actor_user_id)
    bundle = fhir_res.get("bundle", {})
    summary = {
        "document_id": target_doc.document_id,
        "verification_status": target_doc.verification_status,
        "unified_risk_score": target_doc.unified_risk_score,
        "fhir_entries": len(bundle.get("entry", [])),
        "target_endpoint": connector.endpoint_url if connector else "HIS_DEFAULT",
    }
    exch = HealthcareExchangeRecord(
        patient_id=patient.patient_id,
        document_id=target_doc.document_id,
        connector_id=connector.connector_id if connector else None,
        system_type="HIS",
        direction="OUTBOUND",
        protocol="HL7_FHIR_R4",
        payload_sha256=_hash_payload(bundle),
        status="COMPLETED",
        summary_json=summary,
        initiated_by=actor_user_id,
    )
    db.session.add(exch)
    db.session.commit()
    return {"success": True, "exchange": exch.to_dict(), "fhir_bundle": bundle, "summary": summary}


def sync_lims_order(
    patient_id: int,
    actor_user_id: int,
    direction: str = "INBOUND",
    payload: dict = None,
    document_id: int = None,
    connector_id: int = None,
) -> dict:
    """
    Laboratory Information Management System (LIMS) Integration:
    - INBOUND: Ingests structured specimen accession & LOINC test observations from LIMS.
    - OUTBOUND: Pushes verified laboratory quality/authenticity packet back to NABL LIMS.
    """
    seed_default_connectors()
    patient = Patient.query.get(patient_id)
    if not patient:
        return {"success": False, "error": f"Patient #{patient_id} not found."}

    connector = (
        ExternalSystemConnector.query.get(connector_id)
        if connector_id
        else ExternalSystemConnector.query.filter_by(system_type="LIMS", is_active=True).first()
    )
    payload = payload or {}
    direction = (direction or "INBOUND").strip().upper()

    if direction == "INBOUND":
        lab_name = (payload.get("lab_name") or (connector.facility_name if connector else "Apex Diagnostic Center")).strip()
        accession_id = (payload.get("accession_id") or f"LIMS-{uuid.uuid4().hex[:8].upper()}").strip()
        report_date = (payload.get("report_date") or datetime.utcnow().strftime("%Y-%m-%d")).strip()
        observations = payload.get("observations") or [
            {"field_name": "hemoglobin", "label": "Hemoglobin", "value": "14.1", "unit": "g/dL", "reference_range": "13.0 - 17.0"},
            {"field_name": "fasting_glucose", "label": "Fasting Glucose", "value": "94", "unit": "mg/dL", "reference_range": "70 - 100"},
        ]

        raw_lines = [f"LIMS Accession Report {accession_id}", f"Laboratory: {lab_name}", f"Date: {report_date}"]
        for ob in observations:
            raw_lines.append(f"{ob.get('label', ob.get('field_name'))}: {ob.get('value')} {ob.get('unit', '')} (Ref: {ob.get('reference_range', '')})")
        raw_text = "\n".join(raw_lines)
        sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

        doc = MedicalDocument(
            patient_id=patient.patient_id,
            uploader_id=actor_user_id,
            document_type="lab_report",
            original_filename=f"{accession_id}_lims.json",
            stored_filename=f"{uuid.uuid4().hex}_lims.json",
            file_path="lims_virtual_sync",
            file_size_bytes=len(raw_text.encode("utf-8")),
            mime_type="application/json",
            sha256_hash=sha,
            upload_status="uploaded",
            processing_status="extracted",
            ocr_method="LIMS Structured Feed",
            average_confidence=1.0,
            extracted_text_raw=raw_text,
            report_number=accession_id,
            report_date=report_date,
        )
        db.session.add(doc)
        db.session.flush()

        db.session.add_all([
            ExtractedField(document_id=doc.document_id, field_category="patient", field_name="patient_name", field_label="Patient Name", extracted_value=patient.full_name, confidence=1.0),
            ExtractedField(document_id=doc.document_id, field_category="lab", field_name="lab_name", field_label="Laboratory", extracted_value=lab_name, confidence=1.0),
            ExtractedField(document_id=doc.document_id, field_category="date", field_name="report_date", field_label="Report Date", extracted_value=report_date, confidence=1.0),
            ExtractedField(document_id=doc.document_id, field_category="report_info", field_name="report_no", field_label="Accession ID", extracted_value=accession_id, confidence=1.0),
        ])
        for ob in observations:
            db.session.add(ExtractedField(
                document_id=doc.document_id,
                field_category="lab_test",
                field_name=str(ob.get("field_name", "test")).lower()[:80],
                field_label=str(ob.get("label") or ob.get("field_name") or "Lab Test"),
                extracted_value=str(ob.get("value", "")),
                unit=ob.get("unit") or None,
                reference_range=ob.get("reference_range") or None,
                confidence=1.0,
            ))
        db.session.commit()
        tag_document_concepts(doc.document_id)

        summary = {
            "accession_id": accession_id,
            "lab_name": lab_name,
            "observation_count": len(observations),
            "created_document_id": doc.document_id,
        }
        exch = HealthcareExchangeRecord(
            patient_id=patient.patient_id,
            document_id=doc.document_id,
            connector_id=connector.connector_id if connector else None,
            system_type="LIMS",
            direction="INBOUND",
            protocol=connector.protocol if connector else "REST_LOINC_JSON",
            payload_sha256=_hash_payload(summary),
            status="COMPLETED",
            summary_json=summary,
            initiated_by=actor_user_id,
        )
        db.session.add(exch)
        db.session.add(AuditTrailLog(
            user_id=actor_user_id,
            action_type="LIMS_INTEGRATION_SYNC",
            details=f"INBOUND LIMS feed ingested Doc #{doc.document_id} ({accession_id}, {len(observations)} lab observations).",
            ip_address="127.0.0.1",
        ))
        db.session.commit()
        return {"success": True, "exchange": exch.to_dict(), "document_id": doc.document_id, "summary": summary}

    # OUTBOUND LIMS QC & verification acknowledgment
    target_doc = (
        MedicalDocument.query.get(document_id)
        if document_id
        else MedicalDocument.query.filter_by(patient_id=patient.patient_id, document_type="lab_report").order_by(MedicalDocument.upload_timestamp.desc()).first()
    )
    if not target_doc:
        return {"success": False, "error": "No laboratory report available for LIMS outbound sync."}

    summary = {
        "document_id": target_doc.document_id,
        "report_number": target_doc.report_number,
        "verification_status": target_doc.verification_status,
        "tamper_risk_level": target_doc.tamper_risk_level,
        "target_endpoint": connector.endpoint_url if connector else "LIMS_DEFAULT",
    }
    exch = HealthcareExchangeRecord(
        patient_id=patient.patient_id,
        document_id=target_doc.document_id,
        connector_id=connector.connector_id if connector else None,
        system_type="LIMS",
        direction="OUTBOUND",
        protocol="REST_LOINC_JSON",
        payload_sha256=_hash_payload(summary),
        status="COMPLETED",
        summary_json=summary,
        initiated_by=actor_user_id,
    )
    db.session.add(exch)
    db.session.commit()
    return {"success": True, "exchange": exch.to_dict(), "summary": summary}


def export_patient_ehr_record(patient_id: int, actor_user_id: int = None, consent_token: str = None) -> dict:
    """
    Electronic Health Record (EHR) Integration:
    Aggregates verified patient demographics, ABHA authorization profile, clinical terminology
    concepts, longitudinal observations, and HL7 FHIR R4 patient/report resources into an
    interoperable EHR record.
    """
    ensure_integration_tables()
    patient = Patient.query.get(patient_id)
    if not patient:
        return {"success": False, "error": f"Patient #{patient_id} not found."}

    docs = MedicalDocument.query.filter_by(patient_id=patient_id).order_by(MedicalDocument.upload_timestamp.desc()).all()
    if consent_token and docs:
        consent_res = consent_service.validate_token_access(consent_token, docs[0].document_id, action="EHR_EXPORT")
        if not consent_res.get("allowed"):
            return {"success": False, "error": consent_res.get("reason", "Consent denied"), "status_code": 403}

    abha_profile = ABHAProfile.query.filter_by(patient_id=patient_id).first()
    fhir_patient = fhir_service.generate_fhir_patient(patient)

    ehr_documents = []
    clinical_observations = []
    for d in docs:
        cert = DocumentDigitalCertificate.query.filter_by(document_id=d.document_id, is_revoked=False).first()
        ehr_documents.append({
            "document_id": d.document_id,
            "document_type": d.document_type,
            "filename": d.original_filename,
            "verification_status": d.verification_status,
            "report_date": d.report_date,
            "report_number": d.report_number,
            "sha256_hash": d.sha256_hash,
            "digital_certificate_token": cert.verification_token if cert else None,
        })
        for f in d.extracted_fields.filter_by(field_category="lab_test").all():
            clinical_observations.append({
                "document_id": d.document_id,
                "test_name": f.field_label or f.field_name,
                "value": f.display_value,
                "unit": f.unit or "",
                "reference_range": f.reference_range or "",
            })

    ehr_package = {
        "ehr_standard": "HL7_FHIR_R4_ABDM_EHR",
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "patient": patient.to_dict(),
        "fhir_patient": fhir_patient,
        "abha_authorization": abha_profile.to_dict() if abha_profile else {"is_verified": False},
        "clinical_profile": {
            "blood_group": patient.blood_group,
            "allergies": patient.allergies,
            "chronic_conditions": patient.chronic_conditions,
        },
        "documents_count": len(ehr_documents),
        "documents": ehr_documents,
        "observations": clinical_observations[:50],
    }

    exch = HealthcareExchangeRecord(
        patient_id=patient_id,
        system_type="EHR",
        direction="OUTBOUND",
        protocol="HL7_FHIR_R4_EHR",
        consent_token=consent_token,
        payload_sha256=_hash_payload(ehr_package),
        status="COMPLETED",
        summary_json={"documents_count": len(ehr_documents), "observations_count": len(clinical_observations)},
        initiated_by=actor_user_id,
    )
    db.session.add(exch)
    db.session.commit()
    return {"success": True, "ehr_record": ehr_package, "exchange_id": exch.exchange_id}


def import_patient_ehr_summary(patient_id: int, actor_user_id: int, payload: dict) -> dict:
    """Imports external EHR allergies, chronic conditions, and blood group into Patient record."""
    ensure_integration_tables()
    patient = Patient.query.get(patient_id)
    if not patient:
        return {"success": False, "error": f"Patient #{patient_id} not found."}

    if payload.get("blood_group"):
        patient.blood_group = str(payload["blood_group"]).strip()[:10]
    if payload.get("allergies"):
        patient.allergies = str(payload["allergies"]).strip()
    if payload.get("chronic_conditions"):
        patient.chronic_conditions = str(payload["chronic_conditions"]).strip()

    exch = HealthcareExchangeRecord(
        patient_id=patient_id,
        system_type="EHR",
        direction="INBOUND",
        protocol="HL7_FHIR_R4_EHR",
        payload_sha256=_hash_payload(payload),
        status="COMPLETED",
        summary_json={"updated_fields": [k for k in ("blood_group", "allergies", "chronic_conditions") if payload.get(k)]},
        initiated_by=actor_user_id,
    )
    db.session.add(exch)
    db.session.add(AuditTrailLog(
        user_id=actor_user_id,
        action_type="EHR_INBOUND_IMPORT",
        details=f"Imported external EHR medical summary for Patient #{patient_id}.",
        ip_address="127.0.0.1",
    ))
    db.session.commit()
    return {"success": True, "patient": patient.to_dict(), "exchange": exch.to_dict()}


def exchange_medical_document(
    document_id: int,
    target_facility: str,
    actor_user_id: int = None,
    consent_token: str = None,
    protocol: str = "HL7_FHIR_R4",
) -> dict:
    """
    Medical Document Exchange:
    Packages a MedicalDocument, its FHIR R4 Bundle, and its Digital Certificate QR token
    for cross-institution exchange after verifying consent/authorization and target registry status.
    """
    ensure_integration_tables()
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        return {"success": False, "error": f"Document #{document_id} not found.", "status_code": 404}

    # If a consent token is provided (external exchange), strictly enforce consent directive scope/expiry
    if consent_token:
        c_res = consent_service.validate_token_access(consent_token, document_id, action="EXCHANGE")
        if not c_res.get("allowed"):
            exch_denied = HealthcareExchangeRecord(
                patient_id=doc.patient_id,
                document_id=document_id,
                system_type="DOC_EXCHANGE",
                direction="OUTBOUND",
                protocol=protocol,
                consent_token=consent_token,
                status="DENIED",
                summary_json={"target_facility": target_facility, "reason": c_res.get("reason")},
                initiated_by=actor_user_id,
            )
            db.session.add(exch_denied)
            db.session.commit()
            return {"success": False, "error": c_res.get("reason"), "status_code": 403}

    fhir_res = fhir_service.generate_fhir_bundle(document_id, user_id=actor_user_id)
    bundle = fhir_res.get("bundle", {})
    cert = DocumentDigitalCertificate.query.filter_by(document_id=document_id, is_revoked=False).first()
    reg_res = registry_service.verify_hospital(hospital_name=target_facility)

    packet = {
        "exchange_protocol": protocol,
        "document_id": doc.document_id,
        "document_type": doc.document_type,
        "sha256_hash": doc.sha256_hash,
        "verification_status": doc.verification_status,
        "target_facility": target_facility,
        "target_registry_verified": bool(reg_res.get("matched") and reg_res.get("status") == "VERIFIED"),
        "digital_certificate_token": cert.verification_token if cert else None,
        "fhir_bundle": bundle,
    }
    packet_sha = _hash_payload(packet)

    exch = HealthcareExchangeRecord(
        patient_id=doc.patient_id,
        document_id=document_id,
        system_type="DOC_EXCHANGE",
        direction="OUTBOUND",
        protocol=protocol,
        consent_token=consent_token,
        payload_sha256=packet_sha,
        status="COMPLETED",
        summary_json={
            "target_facility": target_facility,
            "target_registry_verified": bool(reg_res.get("matched") and reg_res.get("status") == "VERIFIED"),
            "has_digital_certificate": bool(cert),
        },
        initiated_by=actor_user_id,
    )
    db.session.add(exch)
    db.session.add(AuditTrailLog(
        user_id=actor_user_id or doc.uploader_id,
        action_type="MEDICAL_DOCUMENT_EXCHANGED",
        details=f"Exchanged Document #{document_id} with '{target_facility}' via {protocol} (Checksum: {packet_sha[:12]}...).",
        ip_address="127.0.0.1",
    ))
    db.session.commit()

    return {"success": True, "exchange": exch.to_dict(), "packet": packet}
