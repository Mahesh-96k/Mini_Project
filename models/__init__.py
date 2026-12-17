from core.extensions import db
from models.user import User, EmailOTP, LoginActivity, AuditTrailLog
from models.patient import Patient
from models.document import (
    MedicalDocument,
    ExtractedField,
    FieldCorrectionHistory,
    DuplicateRecord,
    TamperRecord,
    VerificationCase,
    ReportComparisonRecord,
    PrescriptionConsistencyRecord,
    BillingAuditRecord,
    DocumentRiskEvaluation,
)
from models.lab_quality import LabFacility, LabDeltaCheckLog
from models.insurance import InsuranceClaim
from models.terminology import MedicalConceptMapping, DocumentCodeTag
from models.qr_verification import DocumentDigitalCertificate, QRScanVerificationLog
from models.biomarker_trends import BiomarkerTrajectoryAlert
from models.image_forensics import ForensicImageAnalysis
from models.document_classifier import DocumentClassificationRecord
from models.ml_fraud_model import MLFraudPrediction
from models.ela_forensics import ELAForensicRecord
from models.clinical_nlp import ClinicalNLPEntity
from models.fhir_interop import FHIRExportLog
from models.abha_link import ABHAProfile
from models.national_registry import DoctorRegistryEntry, HospitalRegistryEntry, RegistryVerificationAudit
from models.multilingual_ocr import MultilingualOCRRecord
from models.platform_analytics import ReviewerSLALog
from models.consent import PatientConsentDirective, ConsentAccessLog
from models.xai_explanation import XAIExplanationRecord
from models.notification import Notification

__all__ = [
    "db",
    "User",
    "EmailOTP",
    "LoginActivity",
    "AuditTrailLog",
    "Patient",
    "Notification",
    "MedicalDocument",
    "ExtractedField",
    "FieldCorrectionHistory",
    "DuplicateRecord",
    "TamperRecord",
    "VerificationCase",
    "ReportComparisonRecord",
    "PrescriptionConsistencyRecord",
    "BillingAuditRecord",
    "DocumentRiskEvaluation",
    "LabFacility",
    "LabDeltaCheckLog",
    "InsuranceClaim",
    "MedicalConceptMapping",
    "DocumentCodeTag",
    "DocumentDigitalCertificate",
    "QRScanVerificationLog",
    "BiomarkerTrajectoryAlert",
    "ForensicImageAnalysis",
    "DocumentClassificationRecord",
    "MLFraudPrediction",
    "ELAForensicRecord",
    "ClinicalNLPEntity",
    "FHIRExportLog",
    "ABHAProfile",
    "DoctorRegistryEntry",
    "HospitalRegistryEntry",
    "RegistryVerificationAudit",
    "MultilingualOCRRecord",
    "ReviewerSLALog",
    "PatientConsentDirective",
    "ConsentAccessLog",
    "XAIExplanationRecord",
]
