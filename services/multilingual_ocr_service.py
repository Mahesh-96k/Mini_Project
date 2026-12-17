import re
import json
from datetime import datetime, timezone
from core.extensions import db
from models.document import MedicalDocument
from models.multilingual_ocr import MultilingualOCRRecord
from models.user import AuditTrailLog


class MultilingualOCRService:
    # Indic Medical Concept Dictionary: (pattern, english_term, code_type, code, loinc_unit)
    INDIC_MEDICAL_LEXICON = [
        # Hindi / Devanagari
        (r"रक्त\s*चाप|रक्तचाप", "Blood Pressure", "LOINC", "85354-9", "mmHg"),
        (r"मधुमेह|डायबिटीज", "Diabetes Mellitus", "ICD-10", "E11", ""),
        (r"हीमोग्लोबिन|हिमोग्लोबिन", "Hemoglobin", "LOINC", "718-7", "g/dL"),
        (r"रक्त\s*शर्करा|शर्करा\s*का\s*स्तर|शर्करा", "Blood Glucose", "LOINC", "2345-7", "mg/dL"),
        (r"यकृत\s*कार्य|यकृत", "Liver Function Test", "LOINC", "1751-7", "U/L"),
        (r"हृदय\s*रोग|हृदय", "Cardiovascular / Heart Disease", "ICD-10", "I51.9", ""),
        (r"मूत्र\s*विश्लेषण", "Urinalysis", "LOINC", "24356-8", ""),
        (r"प्लेटलेट्स|प्लेटलेट\s*गिनती", "Platelet Count", "LOINC", "777-3", "10^3/uL"),
        (r"कोलेस्ट्रॉल|कोलेस्ट्रोल", "Total Cholesterol", "LOINC", "2093-3", "mg/dL"),
        (r"क्रिएटिनिन|सीरम\s*क्रिएटिनिन", "Serum Creatinine", "LOINC", "2160-0", "mg/dL"),
        (r"सामान्य", "Normal", "STATUS", "NORMAL", ""),
        (r"उच्च", "High / Elevated", "STATUS", "HIGH", ""),
        (r"निम्न", "Low / Decreased", "STATUS", "LOW", ""),

        # Kannada
        (r"ರಕ್ತದೊತ್ತಡ", "Blood Pressure", "LOINC", "85354-9", "mmHg"),
        (r"ಮಧುಮೇಹ", "Diabetes Mellitus", "ICD-10", "E11", ""),
        (r"ಹಿಮೋಗ್ಲೋಬಿನ್", "Hemoglobin", "LOINC", "718-7", "g/dL"),
        (r"ರಕ್ತದಲ್ಲಿನ\s*ಸಕ್ಕರೆ|ಸಕ್ಕರೆ\s*ಪ್ರಮಾಣ", "Blood Glucose", "LOINC", "2345-7", "mg/dL"),
        (r"ಯಕೃತ್ತು\s*ಕಾರ್ಯ|ಯಕೃತ್ತು", "Liver Function Test", "LOINC", "1751-7", "U/L"),
        (r"ಹೃದಯ", "Cardiovascular / Heart", "ICD-10", "I51.9", ""),
        (r"ಪ್ಲೇಟ್‌ಲೆಟ್‌ಗಳು", "Platelet Count", "LOINC", "777-3", "10^3/uL"),
        (r"ಕೊಲೆಸ್ಟ್ರಾಲ್", "Total Cholesterol", "LOINC", "2093-3", "mg/dL"),
        (r"ಕ್ರಿಯೇಟಿನೈನ್|ಕ್ರಿಯಾಟಿನೈನ್", "Serum Creatinine", "LOINC", "2160-0", "mg/dL"),
        (r"ಸಾಮಾನ್ಯ", "Normal", "STATUS", "NORMAL", ""),
        (r"ಹೆಚ್ಚು", "High / Elevated", "STATUS", "HIGH", ""),
        (r"ಕಡಿಮೆ", "Low / Decreased", "STATUS", "LOW", ""),

        # Tamil
        (r"இரத்த\s*அழுத்தம்", "Blood Pressure", "LOINC", "85354-9", "mmHg"),
        (r"நீரிழிவு", "Diabetes Mellitus", "ICD-10", "E11", ""),
        (r"ஹீமோகுளோபின்", "Hemoglobin", "LOINC", "718-7", "g/dL"),
        (r"இரத்த\s*சர்க்கரை|சர்க்கரை", "Blood Glucose", "LOINC", "2345-7", "mg/dL"),
        (r"கல்லீரல்", "Liver Function Test", "LOINC", "1751-7", "U/L"),
        (r"பிளேட்லெட்", "Platelet Count", "LOINC", "777-3", "10^3/uL"),
        (r"கொலஸ்ட்ரால்", "Total Cholesterol", "LOINC", "2093-3", "mg/dL"),
        (r"கிரியேட்டினின்", "Serum Creatinine", "LOINC", "2160-0", "mg/dL"),
        (r"இயல்பான", "Normal", "STATUS", "NORMAL", ""),
        (r"அதிகம்", "High / Elevated", "STATUS", "HIGH", ""),
        (r"குறைவு", "Low / Decreased", "STATUS", "LOW", ""),
    ]

    def detect_scripts(self, text: str) -> dict:
        """Analyzes Unicode code points to detect scripts and percentages."""
        if not text:
            return {
                "primary_language": "eng",
                "detected_languages": ["English"],
                "script_distribution": {"latin": 100.0},
            }

        counts = {
            "devanagari": 0,
            "kannada": 0,
            "tamil": 0,
            "latin": 0,
            "digits_symbols": 0,
        }

        for char in text:
            code = ord(char)
            if 0x0900 <= code <= 0x097F:
                counts["devanagari"] += 1
            elif 0x0C80 <= code <= 0x0CFF:
                counts["kannada"] += 1
            elif 0x0B80 <= code <= 0x0BFF:
                counts["tamil"] += 1
            elif (0x0041 <= code <= 0x005A) or (0x0061 <= code <= 0x007A):
                counts["latin"] += 1
            elif char.isspace() or char.isdigit() or not char.isalnum():
                counts["digits_symbols"] += 1

        total_letters = counts["devanagari"] + counts["kannada"] + counts["tamil"] + counts["latin"]
        if total_letters == 0:
            return {
                "primary_language": "eng",
                "detected_languages": ["English"],
                "script_distribution": {"latin": 100.0},
            }

        distribution = {
            "devanagari": round((counts["devanagari"] / total_letters) * 100, 1),
            "kannada": round((counts["kannada"] / total_letters) * 100, 1),
            "tamil": round((counts["tamil"] / total_letters) * 100, 1),
            "latin": round((counts["latin"] / total_letters) * 100, 1),
        }

        # Determine active languages and primary
        detected = []
        if distribution["latin"] > 5.0:
            detected.append("English")
        if distribution["devanagari"] > 5.0:
            detected.append("Hindi")
        if distribution["kannada"] > 5.0:
            detected.append("Kannada")
        if distribution["tamil"] > 5.0:
            detected.append("Tamil")

        if not detected:
            detected = ["English"]

        # Primary language by max share
        script_to_lang = {
            "latin": "eng",
            "devanagari": "hin",
            "kannada": "kan",
            "tamil": "tam",
        }
        primary_script = max(distribution, key=distribution.get)
        primary_lang = script_to_lang.get(primary_script, "eng")

        return {
            "primary_language": primary_lang,
            "detected_languages": detected,
            "script_distribution": distribution,
        }

    def translate_and_normalize(self, text: str) -> dict:
        """Translates vernacular Indic medical terms to English and extracts concepts."""
        if not text:
            return {"translated_text": "", "extracted_concepts": []}

        translated_text = text
        extracted_concepts = []

        for pattern, english_term, code_type, code, default_unit in self.INDIC_MEDICAL_LEXICON:
            matches = list(re.finditer(pattern, text, re.IGNORECASE))
            if matches:
                for match in matches:
                    matched_str = match.group(0)

                    # Look ahead for value and unit: e.g. "रक्त शर्करा: 145 mg/dL"
                    snippet = text[match.end() : match.end() + 40]
                    val_match = re.search(r"[:\s\-=]*([\d]+(?:\.[\d]+)?)\s*([a-zA-Z/%^0-9]+)?", snippet)
                    val = val_match.group(1) if val_match else None
                    unit = val_match.group(2) if (val_match and val_match.group(2)) else default_unit

                    concept = {
                        "vernacular_term": matched_str,
                        "english_term": english_term,
                        "coding_system": code_type,
                        "code": code,
                        "extracted_value": val,
                        "unit": unit,
                    }
                    if concept not in extracted_concepts:
                        extracted_concepts.append(concept)

                # Replace vernacular term with English term in translated text
                translated_text = re.sub(pattern, english_term, translated_text, flags=re.IGNORECASE)

        return {
            "translated_text": translated_text,
            "extracted_concepts": extracted_concepts,
        }

    def extract_multilingual_biomarkers(self, text: str) -> list:
        """Extracts all clinical biomarkers identified across vernacular scripts."""
        norm_res = self.translate_and_normalize(text)
        biomarkers = []
        for c in norm_res["extracted_concepts"]:
            if c["coding_system"] == "LOINC" and c["extracted_value"] is not None:
                biomarkers.append({
                    "test_name": c["english_term"],
                    "vernacular_source": c["vernacular_term"],
                    "value": float(c["extracted_value"]),
                    "unit": c["unit"],
                    "loinc_code": c["code"],
                })
        return biomarkers

    def process_document_multilingual(self, document_id: int) -> dict:
        """Executes end-to-end multilingual script detection, translation, and persistence."""
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"success": False, "error": f"Document ID {document_id} not found."}

        raw_text = getattr(doc, "extracted_text_raw", "") or ""

        # Script detection
        script_info = self.detect_scripts(raw_text)

        # Translation & concept mapping
        trans_info = self.translate_and_normalize(raw_text)

        # Upsert MultilingualOCRRecord
        record = MultilingualOCRRecord.query.filter_by(document_id=document_id).first()
        if not record:
            record = MultilingualOCRRecord(document_id=document_id)
            db.session.add(record)

        record.detected_languages = ", ".join(script_info["detected_languages"])
        record.primary_language = script_info["primary_language"]
        record.script_distribution = json.dumps(script_info["script_distribution"])
        record.original_vernacular_text = raw_text
        record.translated_normalized_text = trans_info["translated_text"]
        record.extracted_vernacular_concepts = json.dumps(trans_info["extracted_concepts"])
        record.processed_at = datetime.now(timezone.utc)

        # Audit trail logging
        log_entry = AuditTrailLog(
            user_id=getattr(doc, "uploader_id", None) or getattr(doc, "uploaded_by", None),
            action_type="MULTILINGUAL_OCR_PROCESSED",
            details=f"Document #{document_id} multilingual OCR processed: Langs={record.detected_languages}, Concepts={len(trans_info['extracted_concepts'])}",
        )
        db.session.add(log_entry)
        db.session.commit()

        return {
            "success": True,
            "document_id": document_id,
            "primary_language": record.primary_language,
            "detected_languages": record.detected_languages,
            "script_distribution": script_info["script_distribution"],
            "concepts_count": len(trans_info["extracted_concepts"]),
            "extracted_concepts": trans_info["extracted_concepts"],
            "translated_text": trans_info["translated_text"],
        }


multilingual_ocr_service = MultilingualOCRService()
