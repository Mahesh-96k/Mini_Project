import re
import difflib
from datetime import datetime, timezone
from core.extensions import db
from models.document import MedicalDocument, ExtractedField, TamperRecord
from models.national_registry import DoctorRegistryEntry, HospitalRegistryEntry, RegistryVerificationAudit
from models.user import AuditTrailLog


class NationalRegistryService:
    def __init__(self):
        pass

    def seed_default_registries(self):
        """Populates benchmark national doctor & hospital registries if empty."""
        seeded_doctors = False
        seeded_hospitals = False

        if not DoctorRegistryEntry.query.first():
            doctors = [
                DoctorRegistryEntry(
                    reg_number="KMC-45892",
                    full_name="Dr. Arvind Rao",
                    qualification="MBBS, MD (Pathology)",
                    specialty="Pathology",
                    state_council="Karnataka Medical Council",
                    registration_year=2010,
                    status="Active",
                    hospital_affiliation="Apex Diagnostic Center",
                ),
                DoctorRegistryEntry(
                    reg_number="MCI-12940",
                    full_name="Dr. Priya Sharma",
                    qualification="MBBS, MS (General Surgery)",
                    specialty="General Surgery",
                    state_council="Medical Council of India",
                    registration_year=2012,
                    status="Active",
                    hospital_affiliation="Metro Health Hospital",
                ),
                DoctorRegistryEntry(
                    reg_number="DMC-78321",
                    full_name="Dr. Rajesh Gupta",
                    qualification="MBBS, MD (Cardiology)",
                    specialty="Cardiology",
                    state_council="Delhi Medical Council",
                    registration_year=2008,
                    status="Active",
                    hospital_affiliation="Apollo Care Hospital",
                ),
                DoctorRegistryEntry(
                    reg_number="KMC-99999",
                    full_name="Dr. Suresh Patil",
                    qualification="MBBS",
                    specialty="General Medicine",
                    state_council="Karnataka Medical Council",
                    registration_year=2005,
                    status="Suspended",
                    hospital_affiliation="City Care Hospital",
                ),
                DoctorRegistryEntry(
                    reg_number="TNMC-33412",
                    full_name="Dr. Ananya Nair",
                    qualification="MBBS, MD (Pediatrics)",
                    specialty="Pediatrics",
                    state_council="Tamil Nadu Medical Council",
                    registration_year=2015,
                    status="Expired",
                    hospital_affiliation="Lotus Children Hospital",
                ),
            ]
            for doc in doctors:
                db.session.add(doc)
            seeded_doctors = True

        if not HospitalRegistryEntry.query.first():
            hospitals = [
                HospitalRegistryEntry(
                    rohini_id="ROHINI-560001",
                    hospital_name="Apex Diagnostic Center",
                    facility_type="Diagnostic Center",
                    city="Bengaluru",
                    state="Karnataka",
                    pincode="560001",
                    status="Empanelled",
                    accreditation="NABL",
                ),
                HospitalRegistryEntry(
                    rohini_id="ROHINI-110001",
                    hospital_name="Metro Health Hospital",
                    facility_type="Super Specialty",
                    city="New Delhi",
                    state="Delhi",
                    pincode="110001",
                    status="Empanelled",
                    accreditation="NABH",
                ),
                HospitalRegistryEntry(
                    rohini_id="ROHINI-600001",
                    hospital_name="City Care Hospital",
                    facility_type="General Hospital",
                    city="Chennai",
                    state="Tamil Nadu",
                    pincode="600001",
                    status="Blacklisted",
                    accreditation="None",
                ),
                HospitalRegistryEntry(
                    rohini_id="ROHINI-400001",
                    hospital_name="Apollo Care Hospital",
                    facility_type="Multi Specialty",
                    city="Mumbai",
                    state="Maharashtra",
                    pincode="400001",
                    status="Active",
                    accreditation="NABH",
                ),
                HospitalRegistryEntry(
                    rohini_id="ROHINI-500001",
                    hospital_name="Zenith Pathology Labs",
                    facility_type="Diagnostic Center",
                    city="Hyderabad",
                    state="Telangana",
                    pincode="500001",
                    status="Suspended",
                    accreditation="None",
                ),
            ]
            for hosp in hospitals:
                db.session.add(hosp)
            seeded_hospitals = True

        if seeded_doctors or seeded_hospitals:
            db.session.commit()

        return {"seeded_doctors": seeded_doctors, "seeded_hospitals": seeded_hospitals}

    @staticmethod
    def _normalize_code(code: str) -> str:
        if not code:
            return ""
        return re.sub(r"[^A-Za-z0-9]", "", code).upper()

    @staticmethod
    def _normalize_name(name: str) -> str:
        if not name:
            return ""
        cleaned = re.sub(r"^(?:dr\.?|doctor)\s+", "", name.strip(), flags=re.IGNORECASE)
        cleaned = re.sub(r"[^a-zA-Z\s]", "", cleaned)
        return " ".join(cleaned.lower().split())

    def verify_doctor(self, doctor_name: str = None, reg_number: str = None) -> dict:
        """Cross-checks a doctor's name and registration number against the National Medical Registry."""
        self.seed_default_registries()

        if not reg_number and not doctor_name:
            return {
                "matched": False,
                "status": "NOT_PROVIDED",
                "doctor": None,
                "risk_penalty": 10.0,
                "notes": "No doctor credentials provided on report.",
            }

        matched_entry = None
        match_type = "none"

        # 1. Lookup by registration number
        if reg_number:
            norm_reg = self._normalize_code(reg_number)
            entries = DoctorRegistryEntry.query.all()
            for entry in entries:
                if self._normalize_code(entry.reg_number) == norm_reg:
                    matched_entry = entry
                    match_type = "registration_exact"
                    break

        # 2. Lookup by name if not found by reg
        if not matched_entry and doctor_name:
            norm_target = self._normalize_name(doctor_name)
            entries = DoctorRegistryEntry.query.all()
            best_sim = 0.0
            best_candidate = None
            for entry in entries:
                sim = difflib.SequenceMatcher(
                    None, norm_target, self._normalize_name(entry.full_name)
                ).ratio()
                if sim > best_sim:
                    best_sim = sim
                    best_candidate = entry

            if best_sim >= 0.75:
                matched_entry = best_candidate
                match_type = f"name_fuzzy_{int(best_sim * 100)}pct"

        if not matched_entry:
            return {
                "matched": False,
                "status": "NOT_FOUND",
                "doctor": None,
                "risk_penalty": 50.0,
                "notes": f"Doctor '{doctor_name or reg_number}' not found in National Medical Commission registry.",
            }

        # Check name consistency if reg matched but name was also provided
        if reg_number and doctor_name and match_type == "registration_exact":
            sim = difflib.SequenceMatcher(
                None, self._normalize_name(doctor_name), self._normalize_name(matched_entry.full_name)
            ).ratio()
            if sim < 0.50:
                return {
                    "matched": True,
                    "status": "MISMATCH",
                    "doctor": matched_entry.to_dict(),
                    "risk_penalty": 70.0,
                    "notes": f"License {matched_entry.reg_number} registered to '{matched_entry.full_name}', but document bears '{doctor_name}'.",
                }

        # Check license active status
        if matched_entry.status == "Suspended":
            return {
                "matched": True,
                "status": "SUSPENDED",
                "doctor": matched_entry.to_dict(),
                "risk_penalty": 65.0,
                "notes": f"Practitioner license {matched_entry.reg_number} is SUSPENDED under disciplinary action.",
            }
        elif matched_entry.status in ("Revoked", "Expired"):
            return {
                "matched": True,
                "status": "EXPIRED",
                "doctor": matched_entry.to_dict(),
                "risk_penalty": 40.0,
                "notes": f"Practitioner license {matched_entry.reg_number} is {matched_entry.status.upper()}.",
            }

        return {
            "matched": True,
            "status": "VERIFIED",
            "doctor": matched_entry.to_dict(),
            "risk_penalty": 0.0,
            "notes": f"Active practitioner verified under {matched_entry.state_council}.",
        }

    def verify_hospital(self, hospital_name: str = None, rohini_id: str = None) -> dict:
        """Cross-checks hospital facility and ROHINI code against insurance registry."""
        self.seed_default_registries()

        if not hospital_name and not rohini_id:
            return {
                "matched": False,
                "status": "NOT_PROVIDED",
                "hospital": None,
                "risk_penalty": 10.0,
                "notes": "No hospital or diagnostic center specified on report.",
            }

        matched_entry = None

        if rohini_id:
            norm_rohini = self._normalize_code(rohini_id)
            entries = HospitalRegistryEntry.query.all()
            for entry in entries:
                if self._normalize_code(entry.rohini_id) == norm_rohini:
                    matched_entry = entry
                    break

        if not matched_entry and hospital_name:
            norm_name = self._normalize_name(hospital_name)
            entries = HospitalRegistryEntry.query.all()
            best_sim = 0.0
            best_candidate = None
            for entry in entries:
                sim = difflib.SequenceMatcher(
                    None, norm_name, self._normalize_name(entry.hospital_name)
                ).ratio()
                if sim > best_sim:
                    best_sim = sim
                    best_candidate = entry

            if best_sim >= 0.70:
                matched_entry = best_candidate

        if not matched_entry:
            return {
                "matched": False,
                "status": "NOT_FOUND",
                "hospital": None,
                "risk_penalty": 30.0,
                "notes": f"Healthcare facility '{hospital_name or rohini_id}' not found in ROHINI registry.",
            }

        if matched_entry.status == "Blacklisted":
            return {
                "matched": True,
                "status": "BLACKLISTED",
                "hospital": matched_entry.to_dict(),
                "risk_penalty": 80.0,
                "notes": f"Healthcare facility {matched_entry.hospital_name} is BLACKLISTED by insurance network for fraudulent billing.",
            }
        elif matched_entry.status == "Suspended":
            return {
                "matched": True,
                "status": "SUSPENDED",
                "hospital": matched_entry.to_dict(),
                "risk_penalty": 45.0,
                "notes": f"Facility {matched_entry.hospital_name} is currently SUSPENDED from network empanelment.",
            }

        return {
            "matched": True,
            "status": "VERIFIED",
            "hospital": matched_entry.to_dict(),
            "risk_penalty": 0.0,
            "notes": f"Facility verified ({matched_entry.facility_type}, {matched_entry.accreditation} accredited).",
        }

    def verify_document_registries(self, document_id: int) -> dict:
        """Runs complete doctor and facility cross-verification for a MedicalDocument."""
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"success": False, "error": f"Document ID {document_id} not found."}

        # Gather extracted fields
        fields = ExtractedField.query.filter_by(document_id=document_id).all()
        field_dict = {
            f.field_name.lower().strip(): (f.corrected_value or getattr(f, "extracted_value", None) or getattr(f, "field_value", None))
            for f in fields
        }

        # Find doctor name and reg
        doc_name = (
            field_dict.get("doctor_name")
            or field_dict.get("attending_physician")
            or field_dict.get("referring_doctor")
            or getattr(doc, "attending_doctor", None)
        )
        doc_reg = (
            field_dict.get("doctor_reg_no")
            or field_dict.get("doctor_reg_number")
            or field_dict.get("registration_number")
            or field_dict.get("medical_council_reg")
        )

        # Find hospital name and rohini
        hosp_name = (
            field_dict.get("hospital_name")
            or field_dict.get("facility_name")
            or field_dict.get("lab_name")
            or getattr(doc, "hospital_facility", None)
        )
        rohini_id = (
            field_dict.get("rohini_id")
            or field_dict.get("facility_code")
        )

        # Regex scan raw extracted text if missing
        raw_text = getattr(doc, "extracted_text_raw", "") or getattr(doc, "extracted_text", "") or ""
        if not doc_reg and raw_text:
            m = re.search(r"\b([A-Z]{2,4}[-\s]?[0-9]{4,6})\b", raw_text)
            if m:
                doc_reg = m.group(1)

        if not rohini_id and raw_text:
            m = re.search(r"\b(ROHINI[-\s]?[0-9]{6})\b", raw_text, re.IGNORECASE)
            if m:
                rohini_id = m.group(1).upper()

        # Run verification checks
        doctor_res = self.verify_doctor(doctor_name=doc_name, reg_number=doc_reg)
        hospital_res = self.verify_hospital(hospital_name=hosp_name, rohini_id=rohini_id)

        fraud_score = min(100.0, doctor_res["risk_penalty"] + hospital_res["risk_penalty"])

        # Notes summary
        notes = f"Doctor Audit: {doctor_res['notes']} | Hospital Audit: {hospital_res['notes']}"

        # Escalate tampering records if critical violations found
        if doctor_res["status"] in ("SUSPENDED", "MISMATCH"):
            tamper = TamperRecord(
                document_id=document_id,
                detection_type="fake_doctor_license",
                confidence_score=0.90,
                evidence_description=doctor_res["notes"],
            )
            db.session.add(tamper)

        if hospital_res["status"] == "BLACKLISTED":
            tamper = TamperRecord(
                document_id=document_id,
                detection_type="blacklisted_facility",
                confidence_score=0.98,
                evidence_description=hospital_res["notes"],
            )
            db.session.add(tamper)

        # Upsert RegistryVerificationAudit
        audit = RegistryVerificationAudit.query.filter_by(document_id=document_id).first()
        if not audit:
            audit = RegistryVerificationAudit(document_id=document_id)
            db.session.add(audit)

        audit.doctor_name_extracted = doc_name
        audit.doctor_reg_extracted = doc_reg
        audit.doctor_status = doctor_res["status"]
        audit.hospital_name_extracted = hosp_name
        audit.rohini_id_extracted = rohini_id
        audit.hospital_status = hospital_res["status"]
        audit.fraud_risk_score = fraud_score
        audit.verification_notes = notes
        audit.verified_at = datetime.now(timezone.utc)

        # Audit trail logging
        log_entry = AuditTrailLog(
            user_id=getattr(doc, "uploader_id", None) or getattr(doc, "uploaded_by", None),
            action_type="REGISTRY_VERIFICATION",
            details=f"Document #{document_id} registry cross-checked: Doc={doctor_res['status']}, Hosp={hospital_res['status']}, Risk={fraud_score:.1f}",
        )
        db.session.add(log_entry)
        db.session.commit()

        return {
            "success": True,
            "document_id": document_id,
            "doctor_result": doctor_res,
            "hospital_result": hospital_res,
            "fraud_risk_score": fraud_score,
            "notes": notes,
            "audit_id": audit.audit_id,
        }


registry_service = NationalRegistryService()
