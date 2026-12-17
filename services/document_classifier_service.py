import re
from datetime import datetime
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.naive_bayes import MultinomialNB
from sklearn.pipeline import Pipeline

from core.extensions import db
from models.document import MedicalDocument
from models.document_classifier import DocumentClassificationRecord
from models.user import AuditTrailLog


# Domain Medical Training Corpus for Fast Pre-fitted ML Pipeline
TRAINING_CORPUS = [
    # Lab Reports
    ("Clinical Laboratory Report Hematology Complete Blood Count Hemoglobin 14.2 g/dL RBC 4.8 million/cumm WBC 7200 cells/cumm Platelet Count 250000 /cumm Reference Interval Method Automated Cell Counter Fasting Blood Sugar 95 mg/dL Serum Creatinine 0.9 mg/dL Total Bilirubin 0.8 mg/dL Specimen Blood Serum Pathology Lab", "lab_report"),
    ("Diagnostic Pathology Center Biochemistry Report Patient Serum Glucose Fasting 110 mg/dL Normal Range 70-100 mg/dL HbA1c 6.2 % Estimated Average Glucose Lipid Profile Total Cholesterol 180 mg/dL Triglycerides 140 mg/dL HDL LDL VLDL Specimen Venous Blood Automated Analyzer Pathologist Sign", "lab_report"),
    ("Biochemical Analysis Report Urine Routine Examination Color Pale Yellow Albumin Nil Sugar Nil Pus Cells 2-4 /HPF Epithelial Cells 1-2 RBCs Nil Specific Gravity 1.015 Microscopic Examination Laboratory Technician Authorized Signatory", "lab_report"),
    ("Specialized Immunology Report Thyroid Profile T3 Total 1.2 ng/mL T4 Total 8.5 ug/dL TSH Ultra 2.45 uIU/mL Reference Limits Adult Male Chemiluminescence Immunoassay Specimen Clotted Blood Quality Control Validated", "lab_report"),

    # Prescriptions
    ("Doctor Prescription Clinic Consultation Rx Tab Metformin 500 mg 1-0-1 after food x 30 days Tab Lisinopril 5 mg 1-0-0 morning Tab Atorvastatin 20 mg 0-0-1 night before sleep Advice Diet control light walking Review after 1 month Dr Rajesh Kumar MBBS MD Reg No 45210 Signature", "prescription"),
    ("Medical Prescription Rx Cap Amoxicillin 500mg 1-1-1 three times daily for 5 days after food Syrup Paracetamol 120mg/5ml 5ml SOS for fever Tab Cetirizine 10mg 0-0-1 night Review after 3 days if symptoms persist Dr Sharma Pediatrician", "prescription"),
    ("Outpatient Prescription Slip Rx Tab Pantoprazole 40mg 1-0-0 before breakfast 14 days Tab Domperidone 10mg 1-0-1 before food Syp Gelusil 10ml TDS Avoid spicy food and caffeinated drinks Doctor Consultation Signature Date", "prescription"),
    ("General Physician Rx Tab Azithromycin 500 mg OD x 3 days Tab Levocetirizine 5mg hs x 5 days Syp Ambroxol 10ml TDS warm water gargles Drink plenty of fluids Dr Ananya MD Internal Medicine", "prescription"),

    # Medical Bills
    ("Hospital Inpatient Billing Invoice Bill No INV-2026-8812 Billed to Patient Room Bed Charges ICU 3 days 15000 Pharmacy Medicines Consumables 4500 Operation Theatre Charges 12000 Doctor Consultation Fee 3000 Nursing Care 2000 Subtotal 36500 GST Tax 5% 1825 Total Amount Payable 38325 Payment Status Paid", "medical_bill"),
    ("Pharmacy Cash Receipt Tax Invoice Tax ID GSTIN 29AAACH7712E1Z5 Invoice Number 9921 Cash Bill Customer Patient Name Item Metformin 500mg Qty 60 Rate 3.50 Amount 210.00 Atorvastatin 20mg Qty 30 Rate 8.00 Amount 240.00 Total Net Amount 450.00 Paid by UPI Authorized Signature", "medical_bill"),
    ("Diagnostic Center Cash Receipt Bill Bill Date 12-Nov-2026 Received with thanks from Patient Test CBC 350.00 Fasting Glucose 150.00 Lipid Profile 700.00 Total Charges 1200.00 Discount 0.00 Net Paid 1200.00 Cash Receipt Cashier Stamp", "medical_bill"),
    ("Final Settlement Hospital Bill Inpatient Bill Summary Admission Charges Investigation Fees Surgery Procedure Charges Equipment Monitored Total Billed 85000 Insurance Claim TPA Coverage 60000 Co-pay Patient Due 25000 Receipt Balance Zero", "medical_bill"),

    # Discharge Summaries
    ("Hospital Discharge Summary Department of Cardiology Patient Admission Date 10-Nov-2026 Discharge Date 14-Nov-2026 Chief Complaints Acute retrosternal chest pain shortness of breath History of Present Illness Known hypertensive Clinical Course in Hospital Patient admitted to CCU Coronary Angiography performed successfully Condition at Discharge Hemodynamically stable Final Diagnosis Acute Coronary Syndrome NSTEMI Advice on Discharge Tab Clopidogrel 75mg OD Review after 10 days", "discharge_summary"),
    ("Discharge Summary Inpatient Department Patient Name Age 45 Gender Female Date of Admission 02-Oct-2026 Date of Discharge 06-Oct-2026 Diagnosis Acute Appendicitis Surgical Procedure Laparoscopic Appendectomy under General Anesthesia Course in Hospital Post-operative recovery uneventful Vitals stable Surgical site clean and dry Discharge Instructions Suture removal after 7 days Light diet", "discharge_summary"),
    ("Clinical Summary Discharge Card Diagnosis Dengue Fever with Thrombocytopenia Course in Ward Treated with IV fluids, antipyretics, platelet monitoring Platelets increased from 35000 to 120000 Condition at Discharge Afebrile, vitals normal Follow-up visit in OPD after one week Attending Consultant Sign", "discharge_summary"),

    # Radiology Reports
    ("Department of Radio-Diagnosis Imaging Report MRI Brain Plain and Contrast Clinical Indication Headache and dizziness Technique Multi-planar T1, T2, FLAIR, and DWI sequences Findings Normal cerebral hemispheres Ventricles and sulci normal in size No acute infarct, hemorrhage, or mass effect Impression Normal MRI Brain study Radiologist MD Radiodiagnosis", "radiology_report"),
    ("Digital Radiography X-Ray Chest PA View Clinical Indication Persistent cough Findings Lung fields are clear Bilateral costophrenic angles are sharp Cardiothoracic ratio is normal Both domes of diaphragm are normal Impression No active pulmonary parenchymal lesion seen in chest X-Ray Radiologist Sign", "radiology_report"),
    ("Ultrasound Whole Abdomen and Pelvis Clinical History Abdominal pain Findings Liver normal in size and echotexture Gallbladder well distended, no calculi seen Kidneys normal bilateral corticomedullary differentiation Urinary bladder normal Impression Normal Ultrasonography of Abdomen Radiologist Report", "radiology_report"),
]

# Rule-based Lexical Markers
CLASS_LEXICAL_MARKERS = {
    "lab_report": [
        r"\b(hemoglobin|hgb|rbc|wbc|platelet|creatinine|bilirubin|glucose|hba1c|cholesterol|triglycerides|tsh)\b",
        r"\b(reference (interval|range)|normal range|specimen|automated|pathology|hematology|biochemistry)\b",
        r"\b(mg/dl|g/dl|mmol/l|u/l|cells/cumm|fl|pg)\b",
    ],
    "prescription": [
        r"\b(rx|prescription|prescribed|dosage|sig)\b",
        r"\b(tab|capsule|cap|syrup|syp|injection|inj|tablet)\b",
        r"\b(1-0-1|1-0-0|0-0-1|1-1-1|od|bd|tds|sos|hs|before food|after food)\b",
        r"\b(review after|dr\.|doctor|reg\.?\s*no)\b",
    ],
    "medical_bill": [
        r"\b(invoice|bill no|billed to|receipt|cash bill|tax invoice)\b",
        r"\b(subtotal|total (amount|charges|payable)|gst|tax|discount|due|net amount)\b",
        r"\b(bed charges|icu charges|ot charges|pharmacy charges|consultation fee|paid)\b",
    ],
    "discharge_summary": [
        r"\b(discharge summary|discharge card|admission date|discharge date)\b",
        r"\b(chief complaints|history of present illness|clinical course|course in hospital)\b",
        r"\b(condition at discharge|advice on discharge|final diagnosis|discharge instructions)\b",
    ],
    "radiology_report": [
        r"\b(radiology|radio-diagnosis|x-ray|mri|ct scan|ultrasound|usg|radiography)\b",
        r"\b(clinical indication|technique|findings|impression|t1|t2|flair|coronal|sagittal)\b",
        r"\b(lung fields|parenchymal|cardiothoracic|no acute infarct|radiologist)\b",
    ],
}


class DocumentClassifierService:
    def __init__(self):
        texts, labels = zip(*TRAINING_CORPUS)
        self.pipeline = Pipeline([
            ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=1, lowercase=True)),
            ("clf", MultinomialNB(alpha=0.1)),
        ])
        self.pipeline.fit(texts, labels)
        self.classes = list(self.pipeline.classes_)

    def classify_text(self, text: str) -> dict:
        """
        Classifies medical document text using TF-IDF + Naive Bayes ensemble
        augmented with rule-based lexical markers.
        """
        if not text or not text.strip():
            return {
                "predicted_type": "lab_report",
                "confidence_score": 0.50,
                "second_predicted_type": "prescription",
                "second_confidence": 0.20,
                "features_matched": ["default_fallback"],
                "scores_distribution": {"lab_report": 0.5, "prescription": 0.2, "medical_bill": 0.1, "discharge_summary": 0.1, "radiology_report": 0.1},
            }

        # 1. Machine Learning Class Probabilities
        proba = self.pipeline.predict_proba([text])[0]
        ml_scores = {cls: float(p) for cls, p in zip(self.classes, proba)}

        # 2. Rule-based Lexical Signal Boosting
        lower_text = text.lower()
        rule_scores = {cls: 0.0 for cls in self.classes}
        matched_features = []

        for cls, patterns in CLASS_LEXICAL_MARKERS.items():
            for pat in patterns:
                matches = re.findall(pat, lower_text)
                if matches:
                    rule_scores[cls] += len(matches) * 1.5
                    matched_features.append(f"{cls}:{matches[0] if isinstance(matches[0], str) else matches[0][0]}")

        # Combine ML (60%) + Rule Signals (40%)
        total_rule = sum(rule_scores.values()) or 1.0
        normalized_rule = {cls: rule_scores[cls] / total_rule for cls in self.classes}

        combined_scores = {}
        for cls in self.classes:
            combined = (ml_scores.get(cls, 0.0) * 0.60) + (normalized_rule.get(cls, 0.0) * 0.40)
            combined_scores[cls] = combined

        # Normalize to probability distribution
        total_combined = sum(combined_scores.values()) or 1.0
        final_distribution = {cls: round(score / total_combined, 4) for cls, score in combined_scores.items()}

        sorted_classes = sorted(final_distribution.items(), key=lambda x: x[1], reverse=True)
        top1_class, top1_conf = sorted_classes[0]
        top2_class, top2_conf = sorted_classes[1] if len(sorted_classes) > 1 else (None, 0.0)

        return {
            "predicted_type": top1_class,
            "confidence_score": top1_conf,
            "second_predicted_type": top2_class,
            "second_confidence": top2_conf,
            "features_matched": matched_features[:15],
            "scores_distribution": final_distribution,
        }

    def classify_and_tag_document(self, document_id: int) -> dict:
        """
        Classifies a MedicalDocument in the database, saves DocumentClassificationRecord,
        and synchronizes MedicalDocument.document_type.
        """
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"error": "Document not found"}

        text_to_analyze = doc.extracted_text_raw or ""
        classification = self.classify_text(text_to_analyze)

        # Check existing record
        record = DocumentClassificationRecord.query.filter_by(document_id=document_id).first()
        if not record:
            record = DocumentClassificationRecord(
                document_id=document_id,
                predicted_type=classification["predicted_type"],
                confidence_score=classification["confidence_score"],
                second_predicted_type=classification["second_predicted_type"],
                second_confidence=classification["second_confidence"],
                features_matched=classification["features_matched"],
                scores_distribution=classification["scores_distribution"],
                is_confirmed=False,
                is_overridden=False,
                classified_at=datetime.utcnow(),
            )
            db.session.add(record)
        else:
            if not record.is_overridden:
                record.predicted_type = classification["predicted_type"]
                record.confidence_score = classification["confidence_score"]
                record.second_predicted_type = classification["second_predicted_type"]
                record.second_confidence = classification["second_confidence"]
                record.features_matched = classification["features_matched"]
                record.scores_distribution = classification["scores_distribution"]
                record.classified_at = datetime.utcnow()

        # Update core document type if not manually overridden
        if not record.is_overridden:
            doc.document_type = classification["predicted_type"]

        # Audit Trail Logging
        audit_entry = AuditTrailLog(
            user_id=doc.uploader_id,
            action_type="DOCUMENT_CLASSIFIED",
            ip_address="127.0.0.1",
            details=f"Document #{document_id} auto-classified as '{classification['predicted_type']}' with confidence {classification['confidence_score']:.2%}.",
        )
        db.session.add(audit_entry)
        db.session.commit()

        return {
            "success": True,
            "document_id": document_id,
            "classification": record.to_dict(),
        }

    def override_classification(self, document_id: int, confirmed_type: str, reviewer_id: int) -> dict:
        """
        Allows clinician/reviewer to confirm or override the predicted document type.
        """
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"error": "Document not found"}

        record = DocumentClassificationRecord.query.filter_by(document_id=document_id).first()
        if not record:
            # Create confirmed record directly
            record = DocumentClassificationRecord(
                document_id=document_id,
                predicted_type=doc.document_type,
                confidence_score=1.0,
                is_confirmed=True,
                is_overridden=(doc.document_type != confirmed_type),
                confirmed_type=confirmed_type,
                reviewer_id=reviewer_id,
                classified_at=datetime.utcnow(),
                reviewed_at=datetime.utcnow(),
            )
            db.session.add(record)
        else:
            record.is_confirmed = True
            record.is_overridden = (record.predicted_type != confirmed_type)
            record.confirmed_type = confirmed_type
            record.reviewer_id = reviewer_id
            record.reviewed_at = datetime.utcnow()

        doc.document_type = confirmed_type

        audit_entry = AuditTrailLog(
            user_id=reviewer_id,
            action_type="CLASSIFICATION_OVERRIDDEN",
            ip_address="127.0.0.1",
            details=f"Document #{document_id} classification updated to '{confirmed_type}' by reviewer #{reviewer_id}.",
        )
        db.session.add(audit_entry)
        db.session.commit()

        return {
            "success": True,
            "document_id": document_id,
            "confirmed_type": confirmed_type,
            "is_overridden": record.is_overridden,
            "classification": record.to_dict(),
        }

    def get_classification_stats(self) -> dict:
        """
        Aggregates document classification metrics across all records.
        """
        records = DocumentClassificationRecord.query.all()
        total_classified = len(records)
        type_counts = {cls: 0 for cls in self.classes}
        overridden_count = 0
        confirmed_count = 0
        total_conf = 0.0

        for r in records:
            effective_type = r.confirmed_type if r.is_confirmed and r.confirmed_type else r.predicted_type
            type_counts[effective_type] = type_counts.get(effective_type, 0) + 1
            if r.is_overridden:
                overridden_count += 1
            if r.is_confirmed:
                confirmed_count += 1
            total_conf += (r.confidence_score or 0.0)

        avg_conf = (total_conf / total_classified) if total_classified > 0 else 0.0

        return {
            "total_classified": total_classified,
            "type_counts": type_counts,
            "overridden_count": overridden_count,
            "confirmed_count": confirmed_count,
            "override_rate": round((overridden_count / total_classified) * 100, 1) if total_classified > 0 else 0.0,
            "average_confidence": round(avg_conf, 4),
        }


# Singleton Instance
document_classifier_service = DocumentClassifierService()
