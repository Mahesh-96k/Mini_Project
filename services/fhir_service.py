import uuid
import re
from datetime import datetime
from core.extensions import db
from models.document import MedicalDocument, ExtractedField
from models.patient import Patient
from models.clinical_nlp import ClinicalNLPEntity
from models.fhir_interop import FHIRExportLog
from models.user import AuditTrailLog


LOINC_MAPPING = {
    "hb": ("718-7", "Hemoglobin [Mass/volume] in Blood"),
    "hemoglobin": ("718-7", "Hemoglobin [Mass/volume] in Blood"),
    "fbs": ("1558-6", "Fasting Glucose in Serum/Plasma"),
    "fasting_glucose": ("1558-6", "Fasting Glucose in Serum/Plasma"),
    "hba1c": ("4548-4", "HbA1c MFr Bld"),
    "creatinine": ("2160-0", "Creatinine [Mass/volume] in Serum/Plasma"),
    "serum_creatinine": ("2160-0", "Creatinine [Mass/volume] in Serum/Plasma"),
    "platelets": ("777-3", "Platelets [#/volume] in Blood"),
    "platelet_count": ("777-3", "Platelets [#/volume] in Blood"),
    "total_bilirubin": ("1975-2", "Bilirubin.total [Mass/volume] in Serum/Plasma"),
    "potassium": ("2823-3", "Potassium [Moles/volume] in Serum/Plasma"),
    "sodium": ("2951-2", "Sodium [Moles/volume] in Serum/Plasma"),
    "total_cholesterol": ("2093-3", "Cholesterol [Mass/volume] in Serum/Plasma"),
}


class FHIRService:
    def generate_fhir_patient(self, patient: Patient) -> dict:
        """
        Builds a compliant HL7 FHIR R4 Patient resource.
        """
        if not patient:
            return {}

        return {
            "resourceType": "Patient",
            "id": f"pat-{patient.patient_id}",
            "meta": {
                "profile": ["http://hl7.org/fhir/StructureDefinition/Patient"]
            },
            "identifier": [
                {
                    "use": "usual",
                    "system": "https://meditrust.health/pid",
                    "value": patient.global_pid or f"PAT-{patient.patient_id:04d}",
                }
            ],
            "active": True,
            "name": [
                {
                    "use": "official",
                    "text": patient.full_name,
                }
            ],
            "gender": (patient.gender or "unknown").lower(),
            "birthDate": patient.date_of_birth.isoformat() if patient.date_of_birth else None,
        }

    def generate_fhir_observation(self, field: ExtractedField, patient_id: int) -> dict:
        """
        Builds a compliant HL7 FHIR R4 Observation resource for a laboratory biomarker.
        """
        loinc_info = LOINC_MAPPING.get(field.field_name.lower()) if field.field_name else None
        loinc_code = loinc_info[0] if loinc_info else "30954-2"
        loinc_display = loinc_info[1] if loinc_info else (field.field_label or "Laboratory test")

        # Parse numeric value
        val_str = field.display_value or ""
        num_match = re.search(r"[-+]?\d+(\.\d+)?", val_str)
        numeric_val = float(num_match.group(0)) if num_match else 0.0

        obs = {
            "resourceType": "Observation",
            "id": f"obs-{field.field_id}",
            "meta": {
                "profile": ["http://hl7.org/fhir/StructureDefinition/Observation"]
            },
            "status": "final",
            "category": [
                {
                    "coding": [
                        {
                            "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                            "code": "laboratory",
                            "display": "Laboratory",
                        }
                    ]
                }
            ],
            "code": {
                "coding": [
                    {
                        "system": "http://loinc.org",
                        "code": loinc_code,
                        "display": loinc_display,
                    }
                ],
                "text": field.field_label or field.field_name,
            },
            "subject": {
                "reference": f"Patient/pat-{patient_id}",
            },
            "valueQuantity": {
                "value": numeric_val,
                "unit": field.unit or "",
                "system": "http://unitsofmeasure.org",
            },
        }

        if field.reference_range:
            obs["referenceRange"] = [
                {
                    "text": field.reference_range,
                }
            ]

        return obs

    def generate_fhir_medication_request(self, entity: ClinicalNLPEntity, patient_id: int) -> dict:
        """
        Builds a compliant HL7 FHIR R4 MedicationRequest resource for prescribed drugs.
        """
        return {
            "resourceType": "MedicationRequest",
            "id": f"medrx-{entity.entity_id}",
            "meta": {
                "profile": ["http://hl7.org/fhir/StructureDefinition/MedicationRequest"]
            },
            "status": "active",
            "intent": "order",
            "medicationCodeableConcept": {
                "coding": [
                    {
                        "system": "http://www.nlm.nih.gov/research/umls/rxnorm",
                        "code": entity.standard_code or "unknown",
                        "display": entity.entity_text,
                    }
                ],
                "text": entity.entity_text,
            },
            "subject": {
                "reference": f"Patient/pat-{patient_id}",
            },
            "authoredOn": entity.created_at.isoformat() if entity.created_at else datetime.utcnow().isoformat(),
        }

    def generate_fhir_diagnostic_report(self, doc: MedicalDocument, observation_refs: list) -> dict:
        """
        Builds a compliant HL7 FHIR R4 DiagnosticReport resource.
        """
        return {
            "resourceType": "DiagnosticReport",
            "id": f"diagrep-{doc.document_id}",
            "meta": {
                "profile": ["http://hl7.org/fhir/StructureDefinition/DiagnosticReport"]
            },
            "status": "final",
            "category": [
                {
                    "coding": [
                        {
                            "system": "http://terminology.hl7.org/CodeSystem/v2-0074",
                            "code": "LAB",
                            "display": "Laboratory",
                        }
                    ]
                }
            ],
            "code": {
                "coding": [
                    {
                        "system": "http://loinc.org",
                        "code": "11502-2",
                        "display": "Laboratory report",
                    }
                ],
                "text": doc.original_filename,
            },
            "subject": {
                "reference": f"Patient/pat-{doc.patient_id}",
            },
            "effectiveDateTime": doc.upload_timestamp.isoformat() if doc.upload_timestamp else datetime.utcnow().isoformat(),
            "issued": datetime.utcnow().isoformat(),
            "result": observation_refs,
            "conclusion": f"MediTrust Verification Status: {doc.verification_status.title()}; Unified Tamper Risk: {doc.unified_risk_level.title() if doc.unified_risk_level else 'Low'}.",
        }

    def generate_fhir_bundle(self, document_id: int, user_id: int = None) -> dict:
        """
        Compiles a complete FHIR R4 Bundle (document type) containing
        Patient, DiagnosticReport, Observations, and MedicationRequests.
        """
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"error": "Document not found"}

        patient = Patient.query.get(doc.patient_id)
        if not patient:
            return {"error": "Patient profile not found"}

        bundle_uuid = str(uuid.uuid4())
        timestamp_now = datetime.utcnow().isoformat()

        entries = []

        # 1. Patient Resource
        patient_res = self.generate_fhir_patient(patient)
        entries.append({
            "fullUrl": f"urn:uuid:{uuid.uuid4()}",
            "resource": patient_res,
        })

        # 2. Observations
        fields = ExtractedField.query.filter_by(document_id=document_id).all()
        obs_refs = []
        for f in fields:
            obs = self.generate_fhir_observation(f, patient.patient_id)
            obs_uuid = f"urn:uuid:{uuid.uuid4()}"
            entries.append({
                "fullUrl": obs_uuid,
                "resource": obs,
            })
            obs_refs.append({"reference": f"Observation/{obs['id']}", "display": f.field_label or f.field_name})

        # 3. Diagnostic Report
        diag_report = self.generate_fhir_diagnostic_report(doc, obs_refs)
        entries.append({
            "fullUrl": f"urn:uuid:{uuid.uuid4()}",
            "resource": diag_report,
        })

        # 4. Medication Requests from Clinical NLP Entities
        med_entities = ClinicalNLPEntity.query.filter_by(document_id=document_id, entity_category="MEDICATION").all()
        for med in med_entities:
            med_res = self.generate_fhir_medication_request(med, patient.patient_id)
            entries.append({
                "fullUrl": f"urn:uuid:{uuid.uuid4()}",
                "resource": med_res,
            })

        # Assemble Master FHIR Bundle
        bundle = {
            "resourceType": "Bundle",
            "id": f"bundle-{doc.document_id}",
            "meta": {
                "profile": ["http://hl7.org/fhir/StructureDefinition/Bundle"]
            },
            "identifier": {
                "system": "https://meditrust.health/fhir/bundle",
                "value": bundle_uuid,
            },
            "type": "document",
            "timestamp": timestamp_now,
            "total": len(entries),
            "entry": entries,
        }

        # Persist Export Log
        export_log = FHIRExportLog(
            document_id=document_id,
            patient_id=patient.patient_id,
            fhir_resource_type="Bundle",
            fhir_bundle_json=bundle,
            exported_by_user_id=user_id or doc.uploader_id,
            exported_at=datetime.utcnow(),
        )
        db.session.add(export_log)

        # Audit Trail Logging
        audit = AuditTrailLog(
            user_id=user_id or doc.uploader_id,
            action_type="FHIR_BUNDLE_EXPORTED",
            ip_address="127.0.0.1",
            details=f"Document #{document_id} exported to HL7 FHIR R4 Bundle with {len(entries)} resources.",
        )
        db.session.add(audit)
        db.session.commit()

        return {
            "success": True,
            "document_id": document_id,
            "bundle": bundle,
            "total_resources": len(entries),
        }

    def validate_fhir_resource(self, resource: dict) -> dict:
        """
        Validates core structural constraints of a FHIR R4 resource.
        """
        if not isinstance(resource, dict):
            return {"valid": False, "errors": ["Payload must be a JSON object"]}

        errors = []
        if "resourceType" not in resource:
            errors.append("Missing mandatory 'resourceType' field.")
        if "id" not in resource:
            errors.append("Missing mandatory 'id' field.")

        r_type = resource.get("resourceType")
        if r_type == "Bundle":
            if "type" not in resource:
                errors.append("Bundle missing mandatory 'type' attribute.")
            if "entry" not in resource or not isinstance(resource["entry"], list):
                errors.append("Bundle missing or invalid 'entry' list.")
        elif r_type in ["Observation", "DiagnosticReport", "MedicationRequest"]:
            if "status" not in resource:
                errors.append(f"{r_type} missing mandatory 'status' attribute.")
            if "subject" not in resource:
                errors.append(f"{r_type} missing mandatory 'subject' reference.")

        return {
            "valid": len(errors) == 0,
            "resourceType": r_type,
            "errors": errors,
        }


# Singleton Instance
fhir_service = FHIRService()
