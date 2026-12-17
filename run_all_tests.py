import os
import sys
import unittest
import importlib
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

# Ensure environment variables are loaded
from dotenv import load_dotenv
env_path = os.path.join(BASE_DIR, ".env")
if os.path.exists(env_path):
    load_dotenv(env_path, override=True)
else:
    load_dotenv()

# Pre-load all SQLAlchemy models into metadata
import models

TEST_MODULES = [
    ("Module 1: Authentication & RBAC", "tests.test_auth"),
    ("Module 2: Document Upload & Hybrid OCR", "tests.test_document_ocr"),
    ("Module 3: Multi-Modal Duplicate Detection", "tests.test_duplicate_detection"),
    ("Module 4: Tampering Detection Rules Engine", "tests.test_tampering_detection"),
    ("Module 5: Human Verification Workflow", "tests.test_verification_workflow"),
    ("Module 6: Patient Timeline & History", "tests.test_patient_timeline"),
    ("Module 7: Medical Report Comparison Engine", "tests.test_report_comparison"),
    ("Module 8: Prescription & Report Consistency", "tests.test_prescription_consistency"),
    ("Module 9: Billing Discrepancy Detection", "tests.test_billing_discrepancy"),
    ("Module 10: Unified Explainable Risk Engine", "tests.test_unified_risk_scoring"),
    ("Module 11: Interactive Analytics Dashboard", "tests.test_analytics_dashboard"),
    ("Module 12: Automated PDF Report Engine", "tests.test_pdf_report_generator"),
    ("Module 13: Laboratory Quality Monitoring", "tests.test_lab_quality"),
    ("Module 14: Insurance Claim Adjudication", "tests.test_insurance_claim"),
    ("Module 15: Terminology & LOINC / ICD-10", "tests.test_terminology_service"),
    ("Module 16: QR Digital Signature Verification", "tests.test_qr_verification"),
    ("Module 17: Longitudinal Biomarker Trends", "tests.test_trend_analysis"),
    ("Module 18: Image Forensics & CMFD", "tests.test_image_forensics"),
    ("Module 19: AI Document Classification", "tests.test_document_classifier"),
    ("Module 20: ML Fraud Risk Classifier", "tests.test_ml_fraud_classifier"),
    ("Module 21: Error Level Analysis (ELA)", "tests.test_ela_forensics"),
    ("Module 22: Clinical NLP & Entity Extraction", "tests.test_clinical_nlp"),
    ("Module 23: HL7 FHIR Interoperability", "tests.test_fhir_interop"),
    ("Module 24: ABHA National Health ID Sandbox", "tests.test_abha_integration"),
    ("Module 25: National Doctor & Facility Registry", "tests.test_national_registry"),
    ("Module 26: Multilingual Vernacular OCR", "tests.test_multilingual_ocr"),
    ("Module 27: Enterprise Platform Analytics & SLA", "tests.test_platform_analytics"),
    ("Module 28: Patient Consent Management", "tests.test_consent_service"),
    ("Module 29: Explainable AI (XAI) Attribution", "tests.test_xai_service"),
    ("Quality Verification: Real Lab Report Multi-Page Extraction", "tests.test_real_pdf_extraction"),
    ("Quality Verification: Real Forensic Tampering Detection", "tests.test_tampering_real"),
    ("Quality Verification: DB-Driven Dashboard & Health Manager", "tests.test_dashboard_data"),
    ("Dashboard Fix: Schema & Migration Autorecovery", "tests.test_dashboard_migration"),
    ("Dashboard Fix: Cross-Role Page & View Crawler", "tests.test_dashboard_pages"),
    ("Dashboard Fix: Health Manager CRUD & Reports", "tests.test_health_manager"),
]


def cleanup_db_pool():
    try:
        from core.extensions import db
        if db.engine:
            db.engine.dispose()
    except Exception:
        pass


def run_all_suites():
    print("=" * 80)
    print(" MediTrust Platform: Master Regression Test Suite Runner (All 29 Modules)")
    print("=" * 80)

    total_tests = 0
    total_passed = 0
    total_failed = 0
    total_errors = 0
    start_time = time.time()

    results_summary = []

    for label, mod_name in TEST_MODULES:
        print(f"\n[RUNNING] {label} ({mod_name})...")
        try:
            mod = importlib.import_module(mod_name)
            suite = unittest.defaultTestLoader.loadTestsFromModule(mod)
            runner = unittest.TextTestRunner(verbosity=1)
            result = runner.run(suite)

            passes = result.testsRun - len(result.failures) - len(result.errors)
            total_tests += result.testsRun
            total_passed += passes
            total_failed += len(result.failures)
            total_errors += len(result.errors)

            status = "PASSED" if result.wasSuccessful() else "FAILED"
            results_summary.append((label, result.testsRun, passes, len(result.failures), len(result.errors), status))

        except Exception as e:
            print(f"  [ERROR] Could not run {mod_name}: {e}")
            results_summary.append((label, 0, 0, 0, 1, "ERROR"))
            total_errors += 1
        finally:
            cleanup_db_pool()

    elapsed = time.time() - start_time

    print("\n" + "=" * 80)
    print(" MASTER REGRESSION EXECUTION SUMMARY")
    print("=" * 80)
    print(f"{'Module':<52} {'Ran':<6} {'Passed':<8} {'Status'}")
    print("-" * 80)
    for label, ran, passed, fails, errs, status in results_summary:
        print(f"{label:<52} {ran:<6} {passed:<8} {status}")
    print("-" * 80)
    print(f"Total Suites Run:      {len(TEST_MODULES)}")
    print(f"Total Tests Executed:  {total_tests}")
    print(f"Total Tests Passed:    {total_passed}")
    print(f"Total Failures:        {total_failed}")
    print(f"Total Errors:          {total_errors}")
    print(f"Overall Success Rate:  {(total_passed / total_tests * 100):.1f}%" if total_tests > 0 else "N/A")
    print(f"Total Execution Time:  {elapsed:.2f} seconds")
    print("=" * 80)

    # Restore persistent database schema and demo accounts
    try:
        from app import app
        from core.extensions import db
        from core.seed import seed_demo_users
        with app.app_context():
            db.create_all()
            seed_demo_users()
        print(" Persistent database schema and demo users restored successfully.")
    except Exception as e:
        print(f" Notice during final seed: {e}")

    if total_failed == 0 and total_errors == 0:
        print("\n ALL 29 MODULE TEST SUITES PASSED FLAWLESSLY!")
        return 0
    else:
        print("\n REGRESSION REGISTRATION DEFECTS DETECTED.")
        return 1


if __name__ == "__main__":
    sys.exit(run_all_suites())
