"""
Terminology Service for MediTrust
Standardizes Medical Terminology and Normalizes to Universal Ontologies:
- LOINC for Laboratory Observations
- ICD-10 for Clinical Diagnoses
- RxNorm for Medications & Prescriptions
- SNOMED-CT for Clinical Concepts
"""

import re
import difflib
from datetime import datetime
from core.extensions import db
from models.terminology import MedicalConceptMapping, DocumentCodeTag
from models.document import MedicalDocument, ExtractedField


# ---------------------------------------------------------
# Built-in Ontology Dictionaries
# ---------------------------------------------------------

LOINC_KNOWLEDGE_BASE = [
    {
        "canonical_name": "Glucose, Fasting",
        "code": "1558-6",
        "display_name": "Fasting glucose [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": "70-99",
        "aliases": ["fasting blood sugar", "fbs", "glucose fasting", "fasting glucose", "sugar fasting", "blood sugar fasting", "fasting plasma glucose", "fpg"]
    },
    {
        "canonical_name": "Glucose, Random",
        "code": "2345-7",
        "display_name": "Glucose [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": "70-140",
        "aliases": ["random blood sugar", "rbs", "glucose random", "random glucose", "blood sugar random", "plasma glucose"]
    },
    {
        "canonical_name": "Hemoglobin A1c",
        "code": "4548-4",
        "display_name": "Hemoglobin A1c/Hemoglobin.total in Blood",
        "category": "lab_test",
        "reference_unit": "%",
        "reference_range": "4.0-5.6",
        "aliases": ["hba1c", "glycated hemoglobin", "glycosylated hemoglobin", "a1c", "hb a1c", "glycohemoglobin"]
    },
    {
        "canonical_name": "Creatinine, Serum",
        "code": "2160-0",
        "display_name": "Creatinine [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": "0.6-1.2",
        "aliases": ["serum creatinine", "creatinine", "s creatinine", "s. creatinine", "creat", "creatinine serum"]
    },
    {
        "canonical_name": "Potassium, Serum",
        "code": "2823-3",
        "display_name": "Potassium [Moles/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mmol/L",
        "reference_range": "3.5-5.0",
        "aliases": ["serum potassium", "potassium", "s potassium", "s. potassium", "k+", "k", "serum k"]
    },
    {
        "canonical_name": "Sodium, Serum",
        "code": "2951-2",
        "display_name": "Sodium [Moles/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mmol/L",
        "reference_range": "135-145",
        "aliases": ["serum sodium", "sodium", "s sodium", "s. sodium", "na+", "na", "serum na"]
    },
    {
        "canonical_name": "Hemoglobin",
        "code": "718-7",
        "display_name": "Hemoglobin [Mass/volume] in Blood",
        "category": "lab_test",
        "reference_unit": "g/dL",
        "reference_range": "12.0-17.5",
        "aliases": ["hemoglobin", "hb", "hgb", "total hemoglobin", "blood hemoglobin"]
    },
    {
        "canonical_name": "Leukocytes (WBC)",
        "code": "6690-2",
        "display_name": "Leukocytes [#/volume] in Blood",
        "category": "lab_test",
        "reference_unit": "/mcL",
        "reference_range": "4000-11000",
        "aliases": ["wbc", "total leukocyte count", "tlc", "white blood cells", "white blood cell count", "leukocyte count", "leukocytes"]
    },
    {
        "canonical_name": "Platelets",
        "code": "777-3",
        "display_name": "Platelets [#/volume] in Blood",
        "category": "lab_test",
        "reference_unit": "/mcL",
        "reference_range": "150000-450000",
        "aliases": ["platelet count", "platelets", "plt", "thrombocytes", "total platelets"]
    },
    {
        "canonical_name": "Bilirubin, Total",
        "code": "1975-2",
        "display_name": "Bilirubin.total [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": "0.2-1.2",
        "aliases": ["total bilirubin", "bilirubin total", "s bilirubin", "s. bilirubin", "t. bilirubin"]
    },
    {
        "canonical_name": "Alanine Aminotransferase (ALT/SGPT)",
        "code": "1742-6",
        "display_name": "Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "U/L",
        "reference_range": "7-56",
        "aliases": ["sgpt", "alt", "alanine transaminase", "alanine aminotransferase", "s.g.p.t"]
    },
    {
        "canonical_name": "Aspartate Aminotransferase (AST/SGOT)",
        "code": "1920-8",
        "display_name": "Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "U/L",
        "reference_range": "10-40",
        "aliases": ["sgot", "ast", "aspartate transaminase", "aspartate aminotransferase", "s.g.o.t"]
    },
    {
        "canonical_name": "Urea Nitrogen (BUN)",
        "code": "3094-0",
        "display_name": "Urea nitrogen [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": "7-20",
        "aliases": ["blood urea nitrogen", "bun", "blood urea", "urea", "serum urea", "serum bun"]
    },
    {
        "canonical_name": "Cholesterol, Total",
        "code": "2093-3",
        "display_name": "Cholesterol [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": "<200",
        "aliases": ["total cholesterol", "cholesterol total", "serum cholesterol", "cholesterol"]
    },
    {
        "canonical_name": "HDL Cholesterol",
        "code": "2085-9",
        "display_name": "Cholesterol in HDL [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": ">40",
        "aliases": ["hdl", "hdl cholesterol", "high density lipoprotein", "hdl-c"]
    },
    {
        "canonical_name": "LDL Cholesterol",
        "code": "13457-7",
        "display_name": "Cholesterol in LDL [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": "<100",
        "aliases": ["ldl", "ldl cholesterol", "low density lipoprotein", "ldl-c"]
    },
    {
        "canonical_name": "Triglycerides",
        "code": "2571-8",
        "display_name": "Triglyceride [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/dL",
        "reference_range": "<150",
        "aliases": ["triglycerides", "triglyceride", "serum triglycerides", "tg"]
    },
    {
        "canonical_name": "Thyroid Stimulating Hormone (TSH)",
        "code": "3016-3",
        "display_name": "Thyrotropin [Units/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "uIU/mL",
        "reference_range": "0.4-4.0",
        "aliases": ["tsh", "thyroid stimulating hormone", "thyrotropin", "s tsh"]
    },
    {
        "canonical_name": "C-Reactive Protein (CRP)",
        "code": "1988-5",
        "display_name": "C reactive protein [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "mg/L",
        "reference_range": "<3.0",
        "aliases": ["crp", "c reactive protein", "c-reactive protein", "hs-crp"]
    },
    {
        "canonical_name": "Troponin I, Cardiac",
        "code": "10839-9",
        "display_name": "Troponin I.cardiac [Mass/volume] in Serum or Plasma",
        "category": "lab_test",
        "reference_unit": "ng/mL",
        "reference_range": "<0.04",
        "aliases": ["troponin i", "cardiac troponin i", "ctni", "trop i"]
    }
]

ICD10_KNOWLEDGE_BASE = [
    {
        "canonical_name": "Type 2 Diabetes Mellitus",
        "code": "E11.9",
        "display_name": "Type 2 diabetes mellitus without complications",
        "category": "diagnosis",
        "aliases": ["type 2 diabetes", "t2dm", "diabetes mellitus type 2", "non-insulin dependent diabetes", "type ii diabetes", "diabetes type 2", "niddm"]
    },
    {
        "canonical_name": "Type 1 Diabetes Mellitus",
        "code": "E10.9",
        "display_name": "Type 1 diabetes mellitus without complications",
        "category": "diagnosis",
        "aliases": ["type 1 diabetes", "t1dm", "diabetes mellitus type 1", "insulin dependent diabetes", "type i diabetes", "iddm"]
    },
    {
        "canonical_name": "Essential (Primary) Hypertension",
        "code": "I10",
        "display_name": "Essential (primary) hypertension",
        "category": "diagnosis",
        "aliases": ["hypertension", "high blood pressure", "htn", "essential hypertension", "primary hypertension", "systemic hypertension"]
    },
    {
        "canonical_name": "Chronic Kidney Disease, Unspecified",
        "code": "N18.9",
        "display_name": "Chronic kidney disease, unspecified",
        "category": "diagnosis",
        "aliases": ["chronic kidney disease", "ckd", "chronic renal failure", "crf", "renal insufficiency", "chronic renal disease"]
    },
    {
        "canonical_name": "Acute Myocardial Infarction",
        "code": "I21.9",
        "display_name": "Acute myocardial infarction, unspecified",
        "category": "diagnosis",
        "aliases": ["myocardial infarction", "heart attack", "acute mi", "ami", "stemi", "nstemi", "cardiac infarction"]
    },
    {
        "canonical_name": "Coronary Artery Disease",
        "code": "I25.10",
        "display_name": "Atherosclerotic heart disease of native coronary artery without angina pectoris",
        "category": "diagnosis",
        "aliases": ["coronary artery disease", "cad", "ischemic heart disease", "ihd", "coronary heart disease", "chd"]
    },
    {
        "canonical_name": "Acute Bronchitis",
        "code": "J20.9",
        "display_name": "Acute bronchitis, unspecified",
        "category": "diagnosis",
        "aliases": ["acute bronchitis", "bronchitis", "chest cold"]
    },
    {
        "canonical_name": "Pneumonia, Unspecified",
        "code": "J18.9",
        "display_name": "Pneumonia, unspecified organism",
        "category": "diagnosis",
        "aliases": ["pneumonia", "bacterial pneumonia", "lung infection", "community acquired pneumonia", "cap"]
    },
    {
        "canonical_name": "Urinary Tract Infection",
        "code": "N39.0",
        "display_name": "Urinary tract infection, site not specified",
        "category": "diagnosis",
        "aliases": ["urinary tract infection", "uti", "bladder infection", "cystitis"]
    },
    {
        "canonical_name": "Iron Deficiency Anemia",
        "code": "D50.9",
        "display_name": "Iron deficiency anemia, unspecified",
        "category": "diagnosis",
        "aliases": ["iron deficiency anemia", "anemia", "microcytic anemia", "anaemia", "ida"]
    },
    {
        "canonical_name": "Hyperlipidemia, Unspecified",
        "code": "E78.5",
        "display_name": "Hyperlipidemia, unspecified",
        "category": "diagnosis",
        "aliases": ["hyperlipidemia", "dyslipidemia", "high cholesterol", "hypercholesterolemia", "lipid disorder"]
    },
    {
        "canonical_name": "Hypothyroidism, Unspecified",
        "code": "E03.9",
        "display_name": "Hypothyroidism, unspecified",
        "category": "diagnosis",
        "aliases": ["hypothyroidism", "underactive thyroid", "hypothyroid"]
    },
    {
        "canonical_name": "COVID-19",
        "code": "U07.1",
        "display_name": "COVID-19, virus identified",
        "category": "diagnosis",
        "aliases": ["covid-19", "coronavirus disease", "sars-cov-2 infection", "covid 19", "covid"]
    },
    {
        "canonical_name": "Dengue Fever",
        "code": "A90",
        "display_name": "Dengue fever [classical dengue]",
        "category": "diagnosis",
        "aliases": ["dengue fever", "dengue", "breakbone fever"]
    },
    {
        "canonical_name": "Acute Appendicitis",
        "code": "K35.80",
        "display_name": "Unspecified acute appendicitis",
        "category": "diagnosis",
        "aliases": ["acute appendicitis", "appendicitis"]
    }
]

RXNORM_KNOWLEDGE_BASE = [
    {
        "canonical_name": "Metformin",
        "code": "6809",
        "display_name": "Metformin oral product",
        "category": "medication",
        "aliases": ["metformin", "glucophage", "metformin hydrochloride", "metformin hcl", "glyciphage"]
    },
    {
        "canonical_name": "Lisinopril",
        "code": "29046",
        "display_name": "Lisinopril oral product",
        "category": "medication",
        "aliases": ["lisinopril", "prinivil", "zestril"]
    },
    {
        "canonical_name": "Atorvastatin",
        "code": "83367",
        "display_name": "Atorvastatin oral product",
        "category": "medication",
        "aliases": ["atorvastatin", "lipitor", "atorvastatin calcium", "atorva"]
    },
    {
        "canonical_name": "Amlodipine",
        "code": "17767",
        "display_name": "Amlodipine oral product",
        "category": "medication",
        "aliases": ["amlodipine", "norvasc", "amlodipine besylate", "amlopres"]
    },
    {
        "canonical_name": "Amoxicillin",
        "code": "723",
        "display_name": "Amoxicillin oral product",
        "category": "medication",
        "aliases": ["amoxicillin", "amoxil", "amoxycillin", "mox"]
    },
    {
        "canonical_name": "Azithromycin",
        "code": "18631",
        "display_name": "Azithromycin oral product",
        "category": "medication",
        "aliases": ["azithromycin", "zithromax", "azithral", "z-pack"]
    },
    {
        "canonical_name": "Omeprazole",
        "code": "7646",
        "display_name": "Omeprazole oral product",
        "category": "medication",
        "aliases": ["omeprazole", "prilosec", "omez", "ocid"]
    },
    {
        "canonical_name": "Pantoprazole",
        "code": "40790",
        "display_name": "Pantoprazole oral product",
        "category": "medication",
        "aliases": ["pantoprazole", "protonix", "pan 40", "pantocid"]
    },
    {
        "canonical_name": "Paracetamol (Acetaminophen)",
        "code": "161",
        "display_name": "Acetaminophen oral product",
        "category": "medication",
        "aliases": ["paracetamol", "acetaminophen", "tylenol", "crocin", "calpol", "pcm", "dolo 650", "dolo"]
    },
    {
        "canonical_name": "Aspirin",
        "code": "1191",
        "display_name": "Aspirin oral product",
        "category": "medication",
        "aliases": ["aspirin", "acetylsalicylic acid", "ecosprin", "disprin", "asa"]
    },
    {
        "canonical_name": "Losartan",
        "code": "5224",
        "display_name": "Losartan oral product",
        "category": "medication",
        "aliases": ["losartan", "cozaar", "losar", "losartan potassium"]
    },
    {
        "canonical_name": "Levothyroxine",
        "code": "10582",
        "display_name": "Levothyroxine Sodium oral product",
        "category": "medication",
        "aliases": ["levothyroxine", "synthroid", "eltroxin", "thyronorm"]
    }
]


# ---------------------------------------------------------
# Core Service Functions
# ---------------------------------------------------------

def clean_term_string(term: str) -> str:
    """Cleans punctuation, whitespace, and case for fuzzy matching."""
    if not term:
        return ""
    cleaned = term.lower()
    cleaned = re.sub(r"[^\w\s\-\+]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def seed_default_terminologies():
    """Seeds the MedicalConceptMapping database table with baseline standard ontologies."""
    existing_count = MedicalConceptMapping.query.count()
    if existing_count > 0:
        return existing_count

    inserted = 0
    # Seed LOINC
    for item in LOINC_KNOWLEDGE_BASE:
        for alias in [item["canonical_name"].lower()] + item["aliases"]:
            mapping = MedicalConceptMapping(
                raw_term=alias,
                canonical_name=item["canonical_name"],
                standard_system="LOINC",
                code=item["code"],
                display_name=item["display_name"],
                category=item["category"],
                reference_unit=item.get("reference_unit"),
                reference_range=item.get("reference_range"),
                confidence=1.0,
                is_verified=True,
            )
            db.session.add(mapping)
            inserted += 1

    # Seed ICD-10
    for item in ICD10_KNOWLEDGE_BASE:
        for alias in [item["canonical_name"].lower()] + item["aliases"]:
            mapping = MedicalConceptMapping(
                raw_term=alias,
                canonical_name=item["canonical_name"],
                standard_system="ICD-10",
                code=item["code"],
                display_name=item["display_name"],
                category=item["category"],
                confidence=1.0,
                is_verified=True,
            )
            db.session.add(mapping)
            inserted += 1

    # Seed RxNorm
    for item in RXNORM_KNOWLEDGE_BASE:
        for alias in [item["canonical_name"].lower()] + item["aliases"]:
            mapping = MedicalConceptMapping(
                raw_term=alias,
                canonical_name=item["canonical_name"],
                standard_system="RxNorm",
                code=item["code"],
                display_name=item["display_name"],
                category=item["category"],
                confidence=1.0,
                is_verified=True,
            )
            db.session.add(mapping)
            inserted += 1

    db.session.commit()
    return inserted


def normalize_term(raw_term: str, standard_system: str = None, min_threshold: float = 0.65) -> dict:
    """
    Normalizes any input text or lab/diagnosis string to a standardized ontology concept.
    Uses multi-stage matching:
    1. Exact alias match in DB or in-memory ontology
    2. Substring / Token containment
    3. SequenceMatcher fuzzy similarity
    """
    if not raw_term or not raw_term.strip():
        return {"matched": False, "raw_term": raw_term, "confidence": 0.0}

    cleaned = clean_term_string(raw_term)

    # 1. Check exact match in database first
    query = MedicalConceptMapping.query.filter(
        db.func.lower(MedicalConceptMapping.raw_term) == cleaned
    )
    if standard_system:
        query = query.filter(MedicalConceptMapping.standard_system == standard_system)
    
    exact_db = query.first()
    if exact_db:
        return {
            "matched": True,
            "concept_id": exact_db.concept_id,
            "raw_term": raw_term,
            "canonical_name": exact_db.canonical_name,
            "standard_system": exact_db.standard_system,
            "code": exact_db.code,
            "display_name": exact_db.display_name,
            "category": exact_db.category,
            "reference_unit": exact_db.reference_unit,
            "reference_range": exact_db.reference_range,
            "confidence": 1.0,
            "match_type": "exact",
        }

    # 2. In-memory Knowledge Base Matcher
    systems_to_check = []
    if standard_system == "LOINC" or standard_system is None:
        systems_to_check.append(("LOINC", LOINC_KNOWLEDGE_BASE))
    if standard_system == "ICD-10" or standard_system is None:
        systems_to_check.append(("ICD-10", ICD10_KNOWLEDGE_BASE))
    if standard_system == "RxNorm" or standard_system is None:
        systems_to_check.append(("RxNorm", RXNORM_KNOWLEDGE_BASE))

    best_match = None
    highest_score = 0.0

    for sys_name, kb in systems_to_check:
        for entry in kb:
            # Check aliases
            candidates = [entry["canonical_name"].lower()] + [a.lower() for a in entry["aliases"]]
            for cand in candidates:
                # Exact match
                if cand == cleaned:
                    return {
                        "matched": True,
                        "raw_term": raw_term,
                        "canonical_name": entry["canonical_name"],
                        "standard_system": sys_name,
                        "code": entry["code"],
                        "display_name": entry["display_name"],
                        "category": entry["category"],
                        "reference_unit": entry.get("reference_unit"),
                        "reference_range": entry.get("reference_range"),
                        "confidence": 1.0,
                        "match_type": "exact",
                    }
                
                # Token containment
                if cand in cleaned or cleaned in cand:
                    # Score proportional to length ratio
                    score = min(len(cand), len(cleaned)) / max(len(cand), len(cleaned))
                    score = 0.85 + (0.10 * score)
                    if score > highest_score:
                        highest_score = score
                        best_match = (sys_name, entry, "containment")

                # Fuzzy SequenceMatcher
                ratio = difflib.SequenceMatcher(None, cand, cleaned).ratio()
                if ratio > highest_score:
                    highest_score = ratio
                    best_match = (sys_name, entry, "fuzzy")

    if best_match and highest_score >= min_threshold:
        sys_name, entry, m_type = best_match
        return {
            "matched": True,
            "raw_term": raw_term,
            "canonical_name": entry["canonical_name"],
            "standard_system": sys_name,
            "code": entry["code"],
            "display_name": entry["display_name"],
            "category": entry["category"],
            "reference_unit": entry.get("reference_unit"),
            "reference_range": entry.get("reference_range"),
            "confidence": round(highest_score, 3),
            "match_type": m_type,
        }

    return {
        "matched": False,
        "raw_term": raw_term,
        "confidence": round(highest_score, 3),
        "match_type": "none",
    }


def tag_document_concepts(document_id: int) -> dict:
    """
    Scans a MedicalDocument and its ExtractedFields to normalize and tag all
    recognized medical terminology (LOINC for labs, ICD-10 for diagnoses, RxNorm for drugs).
    Stores results in DocumentCodeTag.
    """
    doc = MedicalDocument.query.get(document_id)
    if not doc:
        return {"error": "Document not found", "tagged_count": 0}

    # Ensure DB terminology tables are populated
    seed_default_terminologies()

    # Clear existing tags for this document to avoid duplicates on re-analysis
    DocumentCodeTag.query.filter_by(document_id=document_id).delete()

    fields = ExtractedField.query.filter_by(document_id=document_id).all()
    tagged_records = []
    seen_codes = set()

    # 1. Process ExtractedFields
    for f in fields:
        term_to_test = f.field_label or f.field_name or ""
        cat = (f.field_category or "").lower()

        target_system = None
        if cat in ["lab_test", "lab", "test"]:
            target_system = "LOINC"
        elif cat in ["diagnosis", "disease", "condition"]:
            target_system = "ICD-10"
        elif cat in ["medication", "prescription", "drug"]:
            target_system = "RxNorm"

        norm_result = normalize_term(term_to_test, standard_system=target_system)
        
        # If no match on label, check extracted_value if it's a diagnosis or medication
        if not norm_result["matched"] and cat in ["diagnosis", "medication"]:
            norm_result = normalize_term(f.extracted_value, standard_system=target_system)

        if norm_result["matched"] and norm_result["confidence"] >= 0.70:
            code_key = f"{norm_result['standard_system']}:{norm_result['code']}"
            if code_key not in seen_codes:
                seen_codes.add(code_key)
                tag = DocumentCodeTag(
                    document_id=document_id,
                    field_id=f.field_id,
                    concept_id=norm_result.get("concept_id"),
                    code_system=norm_result["standard_system"],
                    code=norm_result["code"],
                    display_name=norm_result["display_name"],
                    matched_text=term_to_test,
                    match_confidence=norm_result["confidence"],
                    tag_type=norm_result["category"],
                )
                db.session.add(tag)
                tagged_records.append(tag)

    # 2. Also scan document raw text / summary if available
    raw_text = getattr(doc, "extracted_text_raw", "") or getattr(doc, "extracted_text", "") or ""
    if raw_text:
        text_lower = raw_text.lower()
        # Scan for common diagnoses in text
        for item in ICD10_KNOWLEDGE_BASE:
            for alias in [item["canonical_name"].lower()] + item["aliases"]:
                if len(alias) >= 4 and alias in text_lower:
                    code_key = f"ICD-10:{item['code']}"
                    if code_key not in seen_codes:
                        seen_codes.add(code_key)
                        tag = DocumentCodeTag(
                            document_id=document_id,
                            field_id=None,
                            code_system="ICD-10",
                            code=item["code"],
                            display_name=item["display_name"],
                            matched_text=alias,
                            match_confidence=0.90,
                            tag_type="diagnosis",
                        )
                        db.session.add(tag)
                        tagged_records.append(tag)
                    break

        # Scan for medications in text
        for item in RXNORM_KNOWLEDGE_BASE:
            for alias in [item["canonical_name"].lower()] + item["aliases"]:
                if len(alias) >= 4 and alias in text_lower:
                    code_key = f"RxNorm:{item['code']}"
                    if code_key not in seen_codes:
                        seen_codes.add(code_key)
                        tag = DocumentCodeTag(
                            document_id=document_id,
                            field_id=None,
                            code_system="RxNorm",
                            code=item["code"],
                            display_name=item["display_name"],
                            matched_text=alias,
                            match_confidence=0.90,
                            tag_type="medication",
                        )
                        db.session.add(tag)
                        tagged_records.append(tag)
                    break

    db.session.commit()

    return {
        "document_id": document_id,
        "tagged_count": len(tagged_records),
        "loinc_count": sum(1 for t in tagged_records if t.code_system == "LOINC"),
        "icd10_count": sum(1 for t in tagged_records if t.code_system == "ICD-10"),
        "rxnorm_count": sum(1 for t in tagged_records if t.code_system == "RxNorm"),
        "tags": [t.to_dict() for t in tagged_records],
    }


def get_document_standard_codes(document_id: int) -> list:
    """Retrieves all ontology tags for a given document."""
    tags = DocumentCodeTag.query.filter_by(document_id=document_id).order_by(DocumentCodeTag.match_confidence.desc()).all()
    return [t.to_dict() for t in tags]


def search_concepts(query_text: str, standard_system: str = None, category: str = None, limit: int = 50) -> list:
    """Searches medical concepts across all ontologies."""
    seed_default_terminologies()

    q = MedicalConceptMapping.query
    if standard_system:
        q = q.filter(MedicalConceptMapping.standard_system == standard_system)
    if category:
        q = q.filter(MedicalConceptMapping.category == category)

    if query_text:
        search_pattern = f"%{query_text.strip().lower()}%"
        q = q.filter(
            db.or_(
                MedicalConceptMapping.raw_term.ilike(search_pattern),
                MedicalConceptMapping.canonical_name.ilike(search_pattern),
                MedicalConceptMapping.code.ilike(search_pattern),
                MedicalConceptMapping.display_name.ilike(search_pattern)
            )
        )

    results = q.limit(limit).all()
    # Deduplicate by code and standard system for cleaner UI presentation
    seen = set()
    deduped = []
    for r in results:
        key = f"{r.standard_system}:{r.code}"
        if key not in seen:
            seen.add(key)
            deduped.append(r.to_dict())

    return deduped
