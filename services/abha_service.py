import re
import uuid
from datetime import datetime, date
from difflib import SequenceMatcher

from core.extensions import db
from models.document import MedicalDocument, ExtractedField, TamperRecord
from models.patient import Patient
from models.abha_link import ABHAProfile
from models.user import AuditTrailLog


# In-memory ABDM Sandbox Transactions
ABDM_SANDBOX_TXNS = {}

# Pre-seeded ABDM Sandbox Mock Registry
SANDBOX_ABHA_REGISTRY = {
    "14-1234-5678-9012": {
        "full_name": "Rahul Sharma",
        "gender": "male",
        "date_of_birth": date(1985, 4, 12),
        "abha_address": "rahul.sharma@abdm",
        "mobile": "9876543210",
    },
    "91-9876-5432-1098": {
        "full_name": "Pooja Patil",
        "gender": "female",
        "date_of_birth": date(1992, 8, 24),
        "abha_address": "pooja.patil@abdm",
        "mobile": "9123456780",
    },
}


def validate_abha_number(number: str) -> bool:
    """Validates 14-digit hyphenated ABHA number format: XX-XXXX-XXXX-XXXX."""
    if not number:
        return False
    return bool(re.match(r"^\d{2}-\d{4}-\d{4}-\d{4}$", number.strip()))


def validate_abha_address(address: str) -> bool:
    """Validates ABHA address format: <username>@(abdm|sbx)."""
    if not address:
        return False
    return bool(re.match(r"^[a-zA-Z0-9\._\-]+@(abdm|sbx)$", address.strip().lower()))


def compute_string_similarity(s1: str, s2: str) -> float:
    """Computes token-sorted similarity ratio between two strings."""
    if not s1 or not s2:
        return 0.0
    t1 = " ".join(sorted(re.sub(r"[^a-zA-Z0-9\s]", "", s1.lower()).split()))
    t2 = " ".join(sorted(re.sub(r"[^a-zA-Z0-9\s]", "", s2.lower()).split()))
    return round(SequenceMatcher(None, t1, t2).ratio(), 3)


class ABHAService:
    def request_abha_otp(self, abha_number: str, auth_method: str = "mobile_otp") -> dict:
        """
        Simulates ABDM M1 flow: requests OTP for ABHA authentication.
        """
        cleaned_num = abha_number.strip()
        if not validate_abha_number(cleaned_num):
            return {"success": False, "error": "Invalid ABHA number format. Must be 14 digits as XX-XXXX-XXXX-XXXX."}

        txn_id = f"TXN-ABDM-{uuid.uuid4().hex[:12].upper()}"
        otp = "123456"  # Standard deterministic sandbox OTP

        ABDM_SANDBOX_TXNS[txn_id] = {
            "abha_number": cleaned_num,
            "auth_method": auth_method,
            "otp": otp,
            "created_at": datetime.utcnow(),
        }

        # Resolve masked mobile
        reg_info = SANDBOX_ABHA_REGISTRY.get(cleaned_num)
        mobile_masked = f"XXXXXX{reg_info['mobile'][-4:]}" if reg_info else "XXXXXX9012"

        return {
            "success": True,
            "txn_id": txn_id,
            "auth_method": auth_method,
            "message": f"OTP successfully sent to mobile ending in {mobile_masked} (Sandbox PIN: 123456).",
        }

    def verify_abha_otp(self, txn_id: str, otp: str, patient_id: int) -> dict:
        """
        Simulates ABDM M2/M3 flow: verifies OTP, retrieves verified KYC demographic profile,
        and links ABHA to the MediTrust patient record.
        """
        txn = ABDM_SANDBOX_TXNS.get(txn_id)
        if not txn:
            return {"success": False, "error": "Invalid or expired transaction ID."}

        if otp.strip() != txn["otp"]:
            return {"success": False, "error": "Invalid OTP entered. Please try again."}

        patient = Patient.query.get(patient_id)
        if not patient:
            return {"success": False, "error": "Patient record not found."}

        abha_num = txn["abha_number"]
        reg_info = SANDBOX_ABHA_REGISTRY.get(abha_num, {
            "full_name": patient.full_name,
            "gender": patient.gender or "male",
            "date_of_birth": patient.date_of_birth or date(1990, 1, 1),
            "abha_address": f"{re.sub(r'[^a-zA-Z0-9]', '', patient.full_name).lower()}@abdm",
        })

        # Save or update ABHAProfile
        profile = ABHAProfile.query.filter_by(patient_id=patient_id).first()
        if not profile:
            profile = ABHAProfile(
                patient_id=patient_id,
                abha_number=abha_num,
                abha_address=reg_info["abha_address"],
                is_verified=True,
                kyc_status="verified",
                full_name=reg_info["full_name"],
                gender=reg_info["gender"],
                date_of_birth=reg_info["date_of_birth"],
                auth_method=txn["auth_method"],
                linked_at=datetime.utcnow(),
            )
            db.session.add(profile)
        else:
            profile.abha_number = abha_num
            profile.abha_address = reg_info["abha_address"]
            profile.is_verified = True
            profile.kyc_status = "verified"
            profile.full_name = reg_info["full_name"]
            profile.gender = reg_info["gender"]
            profile.date_of_birth = reg_info["date_of_birth"]
            profile.auth_method = txn["auth_method"]
            profile.linked_at = datetime.utcnow()

        # Audit Trail Logging
        audit = AuditTrailLog(
            user_id=patient.user_id,
            action_type="ABHA_LINKED",
            ip_address="127.0.0.1",
            details=f"Patient #{patient_id} successfully linked and verified with ABHA {abha_num} ({reg_info['abha_address']}).",
        )
        db.session.add(audit)
        db.session.commit()

        # Clean up txn
        ABDM_SANDBOX_TXNS.pop(txn_id, None)

        return {
            "success": True,
            "patient_id": patient_id,
            "profile": profile.to_dict(),
        }

    def verify_document_against_abha(self, document_id: int) -> dict:
        """
        Cross-checks document patient identity against verified ABHA credentials.
        Flags tampering / impersonation if document patient diverges from ABHA holder.
        """
        doc = MedicalDocument.query.get(document_id)
        if not doc:
            return {"error": "Document not found"}

        patient = Patient.query.get(doc.patient_id)
        if not patient or not patient.abha_profile or not patient.abha_profile.is_verified:
            return {
                "verified": False,
                "reason": "No verified ABHA profile linked to this patient.",
                "match_percentage": 0.0,
            }

        abha_profile = patient.abha_profile
        abha_name = abha_profile.full_name

        # Extract document patient name from ExtractedField or raw text
        name_field = ExtractedField.query.filter_by(document_id=document_id, field_name="patient_name").first()
        doc_name = name_field.display_value if name_field else patient.full_name

        sim = compute_string_similarity(abha_name, doc_name)
        sim_pct = round(sim * 100.0, 1)

        is_match = sim >= 0.70

        # If identity mismatch detected, register a TamperRecord
        if not is_match:
            tamper = TamperRecord.query.filter_by(document_id=document_id, detection_type="identity_mismatch").first()
            if not tamper:
                tamper = TamperRecord(
                    document_id=document_id,
                    detection_type="identity_mismatch",
                    severity="critical",
                    confidence_score=round(1.0 - sim, 2),
                    evidence_description=f"ABHA Identity Mismatch: Document patient '{doc_name}' does not match verified ABHA holder '{abha_name}' (Similarity: {sim_pct}%).",
                    page_number=1,
                    analysis_status="flagged",
                    detected_at=datetime.utcnow(),
                )
                db.session.add(tamper)
                db.session.commit()

        return {
            "success": True,
            "is_match": is_match,
            "similarity_percentage": sim_pct,
            "abha_name": abha_name,
            "document_name": doc_name,
            "abha_number": abha_profile.abha_number,
            "abha_address": abha_profile.abha_address,
        }

    def get_patient_abha_profile(self, patient_id: int) -> dict:
        profile = ABHAProfile.query.filter_by(patient_id=patient_id).first()
        return profile.to_dict() if profile else None


# Singleton Instance
abha_service = ABHAService()
