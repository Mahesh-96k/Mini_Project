import os
import unittest
from datetime import date, datetime
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument
from models.document_classifier import DocumentClassificationRecord
from services.document_classifier_service import document_classifier_service


class TestDocumentClassifier(unittest.TestCase):
    def setUp(self):
        os.environ["DATABASE_URL"] = "sqlite:///:memory:"
        os.environ["WTF_CSRF_ENABLED"] = "false"
        os.environ["TESTING"] = "true"

        from app import app
        self.app = app
        self.app.config["TESTING"] = True
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["WTF_CSRF_ENABLED"] = False
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed test users
            self.doctor = User(
                username="dr_classifier",
                email="doctor_class@meditrust.org",
                full_name="Dr. Diagnostic Reviewer",
                role="doctor",
                is_active=True,
            )
            self.doctor.set_password("DoctorPass123!")

            self.patient_user = User(
                username="pat_classifier",
                email="patient_class@meditrust.org",
                full_name="John Document Patient",
                role="patient",
                is_active=True,
            )
            self.patient_user.set_password("PatientPass123!")

            db.session.add_all([self.doctor, self.patient_user])
            db.session.commit()

            self.doctor_id = self.doctor.user_id
            self.patient_user_id = self.patient_user.user_id

            # Seed patient
            self.patient = Patient(
                user_id=self.patient_user_id,
                full_name="John Document Patient",
                global_pid="PAT-CLS-001",
                date_of_birth=date(1985, 3, 20),
                gender="male",
            )
            db.session.add(self.patient)
            db.session.commit()
            self.patient_id = self.patient.patient_id

            # Seed sample document
            self.test_doc = MedicalDocument(
                patient_id=self.patient_id,
                uploader_id=self.doctor_id,
                original_filename="sample_rx_slip.pdf",
                stored_filename="stored_rx_slip.pdf",
                file_path="/tmp/sample_rx_slip.pdf",
                file_size_bytes=1024,
                mime_type="application/pdf",
                sha256_hash="hash_class_rx_001",
                document_type="lab_report",  # initial default
                extracted_text_raw="Doctor Consultation Slip Rx Tab Metformin 500mg 1-0-1 after food x 30 days Tab Atorvastatin 10mg 0-0-1 night Reg No 8812 Dr Sharma",
            )
            db.session.add(self.test_doc)
            db.session.commit()
            self.test_doc_id = self.test_doc.document_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_classify_lab_report_text(self):
        """Test classifying laboratory report text matches lab_report with high confidence."""
        lab_text = """
        METROPOLIS CLINICAL LABORATORIES
        DEPARTMENT OF HEMATOLOGY & CLINICAL PATHOLOGY
        Test: Complete Blood Count (CBC)
        Hemoglobin: 14.5 g/dL (Reference Range: 13.0 - 17.0 g/dL)
        RBC Count: 4.8 million/cumm
        WBC Count: 6800 cells/cumm
        Platelet Count: 240000 /cumm
        Specimen: Whole Blood EDTA
        Method: Automated 5-Part Cell Counter
        Authorized Pathologist Signature
        """
        res = document_classifier_service.classify_text(lab_text)
        self.assertEqual(res["predicted_type"], "lab_report")
        self.assertGreaterEqual(res["confidence_score"], 0.45)
        self.assertIn("lab_report", res["scores_distribution"])
        self.assertGreater(len(res["features_matched"]), 0)

    def test_02_classify_prescription_text(self):
        """Test doctor prescription slip is classified as prescription."""
        rx_text = """
        APOLLO HEALTH CLINIC
        Dr. R. K. Mukherjee, MBBS, MD (General Medicine)
        Reg. No: 44219/KA
        Rx
        1. Tab Metformin 500 mg - 1 tab twice daily (1-0-1) after food x 30 days
        2. Tab Telmisartan 40 mg - 1 tab daily morning (1-0-0) before breakfast
        3. Cap Omeprazole 20 mg - 1 cap daily morning before food
        Advice: Low salt diet, regular brisk walking. Review after 4 weeks.
        Signature & Stamp
        """
        res = document_classifier_service.classify_text(rx_text)
        self.assertEqual(res["predicted_type"], "prescription")
        self.assertGreaterEqual(res["confidence_score"], 0.40)
        self.assertIn("prescription", res["scores_distribution"])

    def test_03_classify_medical_bill_text(self):
        """Test medical bill invoice is classified as medical_bill."""
        bill_text = """
        CITY HOSPITAL INPATIENT BILLING DEPARTMENT
        TAX INVOICE - Bill No: INV-2026-4401
        Billed To: Patient John Doe
        Bed Charges (General Ward 4 Days): Rs. 8000.00
        Consultation Fee (Dr. Mehta): Rs. 2500.00
        Pharmacy & Consumables: Rs. 3400.00
        Subtotal: Rs. 13900.00
        GST (5%): Rs. 695.00
        Total Amount Payable: Rs. 14595.00
        Payment Received via UPI / Cash. Status: Paid
        Authorized Billing Cashier
        """
        res = document_classifier_service.classify_text(bill_text)
        self.assertEqual(res["predicted_type"], "medical_bill")
        self.assertGreaterEqual(res["confidence_score"], 0.40)

    def test_04_classify_discharge_and_radiology(self):
        """Test discharge summary and radiology imaging reports are correctly classified."""
        discharge_text = """
        MAX SUPER SPECIALITY HOSPITAL
        PATIENT DISCHARGE SUMMARY
        Date of Admission: 01-Nov-2026
        Date of Discharge: 05-Nov-2026
        Chief Complaints: High grade fever with chills and joint pain
        History of Present Illness: Patient presented with 4 days history of intermittent fever
        Clinical Course in Hospital: Evaluated and managed with IV fluids, antibiotics, supportive antipyretics
        Condition at Discharge: Hemodynamically stable, afebrile for 48 hours
        Final Diagnosis: Enteric Fever (Typhoid)
        Advice on Discharge: Tab Cefixime 200mg BD x 7 days, follow up in OPD after 1 week
        """
        res_disch = document_classifier_service.classify_text(discharge_text)
        self.assertEqual(res_disch["predicted_type"], "discharge_summary")

        rad_text = """
        DEPARTMENT OF RADIODIAGNOSIS & IMAGING
        MRI BRAIN PLAIN AND CONTRAST REPORT
        Clinical Indication: Chronic headaches and transient vertigo
        Technique: Axial, Sagittal and Coronal T1, T2, and FLAIR MR images obtained
        Findings: Both cerebral hemispheres appear normal with unremarkable grey-white differentiation
        Ventricles and basal cisterns are normal in size. No acute parenchymal lesion or hemorrhage
        Impression: Normal study of brain with no intracranial space-occupying lesion
        Consultant Radiologist MD
        """
        res_rad = document_classifier_service.classify_text(rad_text)
        self.assertEqual(res_rad["predicted_type"], "radiology_report")

    def test_05_database_classify_and_tag_document(self):
        """Test database classification pipeline saves record and updates document type."""
        with self.app.app_context():
            res = document_classifier_service.classify_and_tag_document(self.test_doc_id)
            self.assertTrue(res["success"])
            self.assertEqual(res["classification"]["predicted_type"], "prescription")

            # Check DB persistence
            record = DocumentClassificationRecord.query.filter_by(document_id=self.test_doc_id).first()
            self.assertIsNotNone(record)
            self.assertEqual(record.predicted_type, "prescription")
            self.assertFalse(record.is_confirmed)

            doc = MedicalDocument.query.get(self.test_doc_id)
            self.assertEqual(doc.document_type, "prescription")

            # Check audit log
            audit = AuditTrailLog.query.filter_by(action_type="DOCUMENT_CLASSIFIED").first()
            self.assertIsNotNone(audit)

    def test_06_manual_override_classification(self):
        """Test clinician confirmation and manual override functionality."""
        with self.app.app_context():
            # Initial auto-classification
            document_classifier_service.classify_and_tag_document(self.test_doc_id)

            # Clinician overrides to discharge_summary
            override_res = document_classifier_service.override_classification(
                document_id=self.test_doc_id,
                confirmed_type="discharge_summary",
                reviewer_id=self.doctor_id,
            )
            self.assertTrue(override_res["success"])
            self.assertEqual(override_res["confirmed_type"], "discharge_summary")
            self.assertTrue(override_res["is_overridden"])

            # Verify DB state
            doc = MedicalDocument.query.get(self.test_doc_id)
            self.assertEqual(doc.document_type, "discharge_summary")

            record = DocumentClassificationRecord.query.filter_by(document_id=self.test_doc_id).first()
            self.assertTrue(record.is_confirmed)
            self.assertTrue(record.is_overridden)
            self.assertEqual(record.confirmed_type, "discharge_summary")

            # Verify audit trail
            audit = AuditTrailLog.query.filter_by(action_type="CLASSIFICATION_OVERRIDDEN").first()
            self.assertIsNotNone(audit)

    def test_07_classifier_routes_and_rbac(self):
        """Test web routes, dashboard views, REST APIs, and RBAC security."""
        # 1. Unauthenticated access redirects to login
        resp_unauth = self.client.get("/classifier/dashboard")
        self.assertEqual(resp_unauth.status_code, 302)

        # 2. Login as Doctor
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.doctor_id
            sess["role"] = "doctor"

        resp_dash = self.client.get("/classifier/dashboard")
        self.assertEqual(resp_dash.status_code, 200)
        self.assertIn(b"AI Medical Document Type Classification", resp_dash.data)

        # 3. Inspect document view
        resp_inspect = self.client.get(f"/classifier/inspect/{self.test_doc_id}")
        self.assertEqual(resp_inspect.status_code, 200)
        self.assertIn(b"Document Classification Inspector", resp_inspect.data)

        # 4. REST API classify endpoint
        resp_api = self.client.get(f"/classifier/api/classify?doc_id={self.test_doc_id}")
        self.assertEqual(resp_api.status_code, 200)
        data = resp_api.get_json()
        self.assertTrue(data.get("success"))
        self.assertIn("classification", data)

        # 5. REST API stats endpoint
        resp_stats = self.client.get("/classifier/api/stats")
        self.assertEqual(resp_stats.status_code, 200)
        stats_data = resp_stats.get_json()
        self.assertTrue(stats_data.get("success"))
        self.assertIn("total_classified", stats_data["stats"])


if __name__ == "__main__":
    unittest.main()
