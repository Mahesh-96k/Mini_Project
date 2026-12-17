import os
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import unittest
from app import app
from core.extensions import db
from services.ocr_pipeline import extract_fields_from_pdf_layout, extract_medical_fields, validate_patient_name

SAMPLE_PDF = os.path.join(os.path.dirname(__file__), "fixtures", "sample_lab_report.pdf")


class RealPDFExtractionTestCase(unittest.TestCase):
    def test_sample_pdf_exists(self):
        self.assertTrue(os.path.exists(SAMPLE_PDF), f"Sample report fixture not found at {SAMPLE_PDF}")

    def test_patient_name_validation(self):
        # Should validate clean name
        name, conf = validate_patient_name("Lyubochka Svetka")
        self.assertEqual(name, "Lyubochka Svetka")
        self.assertGreater(conf, 0.9)

        # Blacklist words should be strictly rejected
        for bad in ["BIORAD VARIANT", "Haemoglobin Testing System", "Test Result", "Pathology Lab"]:
            n, c = validate_patient_name(bad)
            self.assertEqual(n, "Not Detected", f"Expected '{bad}' to be rejected")
            self.assertEqual(c, 0.0)

    def test_real_pdf_extraction_demographics(self):
        res = extract_fields_from_pdf_layout(SAMPLE_PDF)
        fields = {f["field_name"]: f for f in res}

        # 1. Patient Name must be exact and clean
        self.assertEqual(fields["patient_name"]["extracted_value"], "Lyubochka Svetka")
        self.assertGreaterEqual(fields["patient_name"]["confidence"], 0.90)

        # 2. Patient ID must not be "istration"
        pid = fields["patient_id"]["extracted_value"]
        self.assertIsNotNone(pid)
        self.assertNotEqual(pid, "istration")
        self.assertEqual(pid, "02232160XXXX")

        # 3. Doctor name must start with Dr.
        doc = fields["doctor_name"]["extracted_value"]
        self.assertIsNotNone(doc)
        self.assertTrue(doc.startswith("Dr."))

        # 4. Prescription & Diagnosis must NOT contain narrative text
        self.assertTrue(fields["prescription"]["extracted_value"] is None or fields["prescription"]["extracted_value"] == "Not Detected")
        self.assertTrue(fields["diagnosis"]["extracted_value"] is None or fields["diagnosis"]["extracted_value"] == "Not Detected")

        # 5. Overall confidence must be computed dynamically, not a constant 0.96
        self.assertTrue(0.40 <= res.overall_confidence <= 0.90)
        self.assertNotEqual(res.overall_confidence, 0.96)
        self.assertGreaterEqual(res.detected_count, 8)

    def test_real_pdf_cbc_and_clinical_tests(self):
        res = extract_fields_from_pdf_layout(SAMPLE_PDF)
        all_tests = {t["test_name"].lower(): t for t in res.all_tests}

        # Verify CBC parameters match ground truth
        self.assertIn("hemoglobin", all_tests)
        self.assertEqual(float(all_tests["hemoglobin"]["value"]), 14.5)
        self.assertIn("g/dl", all_tests["hemoglobin"]["unit"].lower())

        self.assertIn("rbc count", all_tests)
        self.assertEqual(float(all_tests["rbc count"]["value"]), 4.79)

        self.assertIn("hematocrit", all_tests)
        self.assertEqual(float(all_tests["hematocrit"]["value"]), 43.3)

        self.assertIn("mcv", all_tests)
        self.assertEqual(float(all_tests["mcv"]["value"]), 90.3)

        self.assertIn("mch", all_tests)
        self.assertEqual(float(all_tests["mch"]["value"]), 30.2)

        # Verify dynamic test battery count is rich (multi-page)
        self.assertGreaterEqual(len(res.all_tests), 50)


if __name__ == "__main__":
    unittest.main()
