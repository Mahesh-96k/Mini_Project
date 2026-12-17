import re
from datetime import datetime
from core.extensions import db
from models.document import MedicalDocument
from models.clinical_nlp import ClinicalNLPEntity
from models.user import AuditTrailLog


# Clinical Concept Dictionaries with Standard Codes
DIAGNOSES_KB = [
    (r"\b(type 2 diabetes( mellitus)?|t2dm)\b", "E11.9", "Type 2 diabetes mellitus"),
    (r"\b(essential )?(hypertension|htn)\b", "I10", "Essential hypertension"),
    (r"\b(acute coronary syndrome|acs)\b", "I24.9", "Acute coronary syndrome"),
    (r"\b(myocardial infarction|stemi|nstemi)\b", "I21.9", "Acute myocardial infarction"),
    (r"\b(chronic kidney disease|ckd)\b", "N18.9", "Chronic kidney disease"),
    (r"\b(acute )?(appendicitis)\b", "K35.80", "Unspecified acute appendicitis"),
    (r"\b(dengue( fever)?)\b", "A90", "Dengue fever"),
    (r"\b(typhoid( fever)?|enteric fever)\b", "A01.0", "Typhoid fever"),
    (r"\b(thrombocytopenia)\b", "D69.6", "Thrombocytopenia"),
    (r"\b(anemia|anaemia)\b", "D64.9", "Anemia"),
    (r"\b(pneumonia)\b", "J18.9", "Pneumonia"),
    (r"\b(urinary tract infection|uti)\b", "N39.0", "Urinary tract infection"),
]

MEDICATIONS_KB = [
    (r"\b(metformin)\b", "6809", "Metformin"),
    (r"\b(atorvastatin)\b", "83367", "Atorvastatin"),
    (r"\b(lisinopril)\b", "29046", "Lisinopril"),
    (r"\b(telmisartan)\b", "58930", "Telmisartan"),
    (r"\b(amoxicillin)\b", "723", "Amoxicillin"),
    (r"\b(azithromycin)\b", "18631", "Azithromycin"),
    (r"\b(paracetamol|acetaminophen)\b", "161", "Paracetamol"),
    (r"\b(pantoprazole)\b", "40790", "Pantoprazole"),
    (r"\b(omeprazole)\b", "7646", "Omeprazole"),
    (r"\b(clopidogrel)\b", "32968", "Clopidogrel"),
    (r"\b(aspirin)\b", "1191", "Aspirin"),
    (r"\b(cefixime)\b", "20481", "Cefixime"),
    (r"\b(cetirizine|levocetirizine)\b", "20610", "Cetirizine"),
    (r"\b(ambroxol)\b", "668", "Ambroxol"),
    (r"\b(glimepiride)\b", "25789", "Glimepiride"),
]

OBSERVATIONS_KB = [
    (r"\b(hemoglobin|hgb|hb)\b", "718-7", "Hemoglobin [Mass/volume] in Blood"),
    (r"\b(fasting blood sugar|fasting glucose|fbs)\b", "1558-6", "Fasting Glucose in Serum/Plasma"),
    (r"\b(hba1c|glycated hemoglobin)\b", "4548-4", "HbA1c MFr Bld"),
    (r"\b(serum creatinine|creatinine)\b", "2160-0", "Creatinine [Mass/volume] in Serum/Plasma"),
    (r"\b(platelet count|platelets)\b", "777-3", "Platelets [#/volume] in Blood"),
    (r"\b(total bilirubin|bilirubin)\b", "1975-2", "Bilirubin.total [Mass/volume] in Serum/Plasma"),
    (r"\b(potassium|serum potassium)\b", "2823-3", "Potassium [Moles/volume] in Serum/Plasma"),
    (r"\b(sodium|serum sodium)\b", "2951-2", "Sodium [Moles/volume] in Serum/Plasma"),
    (r"\b(total cholesterol|cholesterol)\b", "2093-3", "Cholesterol [Mass/volume] in Serum/Plasma"),
]

ANATOMY_KB = [
    r"\b(brain|cerebral hemispheres|ventricles|sulci)\b",
    r"\b(liver|gallbladder|spleen|pancreas)\b",
    r"\b(kidneys?|urinary bladder)\b",
    r"\b(lungs?|lung fields|costophrenic angles|diaphragm)\b",
    r"\b(heart|cardiothoracic|aorta)\b",
    r"\b(abdomen|pelvis|peritoneum)\b",
]

DOSAGE_PATTERNS = [
    r"\b\d+(\.\d+)?\s*(mg|mcg|g|ml|tablets?|capsules?)\b",
    r"\b(1-0-1|1-0-0|0-0-1|1-1-1|0-1-0)\b",
    r"\b(once daily|twice daily|thrice daily|od|bd|tds|qid|hs|sos|prn)\b",
    r"\b(before (breakfast|food|meals)|after (food|meals))\b",
    r"\b(x\s*\d+\s*(days|weeks|months)|\d+\s*(days|weeks|months))\b",
]

PROVIDER_PATTERNS = [
    r"\b(dr\.\s+[a-z\s\.]+)\b",
    r"\b(reg\.?\s*no[:\s]*[a-z0-9\/\-]+)\b",
    r"\b([a-z\s]+(?:hospital|clinic|nursing home|laboratory|diagnostics))\b",
]


class ClinicalNLPService:
    def extract_clinical_entities(self, text: str) -> list:
        """
        Extracts structured named entities from unstructured clinical text with
        character spans and mapped standard healthcare ontologies.
        """
        if not text or not text.strip():
            return []

        entities = []
        occupied_spans = []

        def span_overlaps(start, end):
            for s, e in occupied_spans:
                if max(start, s) < min(end, e):
                    return True
            return False

        # 1. Diagnoses
        for pattern, code, desc in DIAGNOSES_KB:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                s, e = m.span()
                if not span_overlaps(s, e):
                    entities.append({
                        "category": "DIAGNOSIS",
                        "text": m.group(0),
                        "start_char": s,
                        "end_char": e,
                        "confidence": 0.95,
                        "standard_code": code,
                        "attributes": {"description": desc, "system": "ICD-10-CM"},
                    })
                    occupied_spans.append((s, e))

        # 2. Medications
        for pattern, code, desc in MEDICATIONS_KB:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                s, e = m.span()
                if not span_overlaps(s, e):
                    entities.append({
                        "category": "MEDICATION",
                        "text": m.group(0),
                        "start_char": s,
                        "end_char": e,
                        "confidence": 0.95,
                        "standard_code": code,
                        "attributes": {"description": desc, "system": "RxNorm"},
                    })
                    occupied_spans.append((s, e))

        # 3. Observations / Biomarkers
        for pattern, code, desc in OBSERVATIONS_KB:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                s, e = m.span()
                if not span_overlaps(s, e):
                    entities.append({
                        "category": "OBSERVATION",
                        "text": m.group(0),
                        "start_char": s,
                        "end_char": e,
                        "confidence": 0.95,
                        "standard_code": code,
                        "attributes": {"description": desc, "system": "LOINC"},
                    })
                    occupied_spans.append((s, e))

        # 4. Anatomical Sites
        for pattern in ANATOMY_KB:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                s, e = m.span()
                if not span_overlaps(s, e):
                    entities.append({
                        "category": "ANATOMICAL_SITE",
                        "text": m.group(0),
                        "start_char": s,
                        "end_char": e,
                        "confidence": 0.90,
                        "standard_code": None,
                        "attributes": {"system": "SNOMED-CT Anatomy"},
                    })
                    occupied_spans.append((s, e))

        # 5. Dosage / Frequency Schedules
        for pattern in DOSAGE_PATTERNS:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                s, e = m.span()
                if not span_overlaps(s, e):
                    entities.append({
                        "category": "DOSAGE_SIG",
                        "text": m.group(0),
                        "start_char": s,
                        "end_char": e,
                        "confidence": 0.92,
                        "standard_code": None,
                        "attributes": {"type": "schedule_or_strength"},
                    })
                    occupied_spans.append((s, e))

        # 6. Providers / Hospitals / Doctors
        for pattern in PROVIDER_PATTERNS:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                s, e = m.span()
                if not span_overlaps(s, e):
                    entities.append({
                        "category": "PROVIDER",
                        "text": m.group(0),
                        "start_char": s,
                        "end_char": e,
                        "confidence": 0.90,
                        "standard_code": None,
                        "attributes": {"type": "clinical_provider"},
                    })
                    occupied_spans.append((s, e))

        # Sort chronologically by start character
        entities.sort(key=lambda x: x["start_char"])
        return entities

    def annotate_text_with_markup(self, text: str, entities: list) -> str:
        """
        Renders HTML annotated markup with color-coded highlight spans.
        """
        if not text:
            return ""
        if not entities:
            return text

        # Sort entities by start_char descending so string splicing does not shift offsets
        sorted_ents = sorted(entities, key=lambda x: x["start_char"], reverse=True)
        annotated = text

        for ent in sorted_ents:
            s = ent["start_char"]
            e = ent["end_char"]
            cat = ent["category"].lower()
            code_text = f" [{ent['standard_code']}]" if ent.get("standard_code") else ""
            orig_slice = annotated[s:e]
            replacement = (
                f'<mark class="entity-badge entity-{cat}" '
                f'title="{ent["category"]}{code_text}">{orig_slice}'
                f'<span class="badge-cat-label">{ent["category"][:3]}</span></mark>'
            )
            annotated = annotated[:s] + replacement + annotated[e:]

        return annotated

    def extract_and_persist_entities(self, document_id: int) -> dict:
        """
        Parses document extracted text, clears existing entities for the document,
        and saves newly extracted ClinicalNLPEntity records.
        """
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"error": "Document not found"}

        text = doc.extracted_text_raw or ""
        entities = self.extract_clinical_entities(text)

        # Clear existing entities for this document
        ClinicalNLPEntity.query.filter_by(document_id=document_id).delete()

        created_records = []
        for ent in entities:
            rec = ClinicalNLPEntity(
                document_id=document_id,
                entity_category=ent["category"],
                entity_text=ent["text"],
                start_char=ent["start_char"],
                end_char=ent["end_char"],
                confidence=ent["confidence"],
                standard_code=ent.get("standard_code"),
                attributes_json=ent.get("attributes"),
                created_at=datetime.utcnow(),
            )
            db.session.add(rec)
            created_records.append(rec)

        audit = AuditTrailLog(
            user_id=doc.uploader_id,
            action_type="CLINICAL_NLP_EXTRACTED",
            ip_address="127.0.0.1",
            details=f"Document #{document_id} clinical NLP: extracted {len(created_records)} named medical entities.",
        )
        db.session.add(audit)
        db.session.commit()

        annotated_html = self.annotate_text_with_markup(text, entities)

        return {
            "success": True,
            "document_id": document_id,
            "total_entities": len(created_records),
            "entities": [r.to_dict() for r in created_records],
            "annotated_html": annotated_html,
        }

    def get_document_entities_summary(self, document_id: int) -> dict:
        records = ClinicalNLPEntity.query.filter_by(document_id=document_id).order_by(ClinicalNLPEntity.start_char.asc()).all()
        by_cat = {}
        for r in records:
            cat = r.entity_category
            if cat not in by_cat:
                by_cat[cat] = []
            by_cat[cat].append(r.to_dict())

        return {
            "total_entities": len(records),
            "categories": by_cat,
        }


# Singleton Instance
clinical_nlp_service = ClinicalNLPService()
