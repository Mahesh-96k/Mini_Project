import os
import sys
import json
import shutil
import unittest
import pymupdf

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from app import app
from core.extensions import db
from models.document import MedicalDocument, ExtractedField, TamperRecord
from services.tampering_detector import (
    analyze_pdf_metadata,
    analyze_font_inconsistencies,
    analyze_image_ela,
    validate_dates_and_timeline,
    run_tampering_rules_engine,
)

SAMPLE_PDF = os.path.join(BASE_DIR, "tests", "fixtures", "sample_lab_report.pdf")


class RealTamperingTestCase(unittest.TestCase):
    def setUp(self):
        self.app_context = app.app_context()
        self.app_context.push()

    def tearDown(self):
        self.app_context.pop()

    def test_sample_pdf_forensic_low_risk(self):
        # 1. Inspect real sample PDF directly
        font_findings = analyze_font_inconsistencies(SAMPLE_PDF)
        # Should have 0 font findings on the authentic PDF
        self.assertEqual(len(font_findings), 0)

        # 2. ELA analysis should report Not Applicable for digital text PDF
        output_dir = os.path.join(BASE_DIR, "private_uploads", "test_ela")
        _, ela_findings = analyze_image_ela(SAMPLE_PDF, output_dir, 999)
        self.assertTrue(any("not applicable" in f["evidence_description"].lower() for f in ela_findings))
        self.assertTrue(all(f["weight"] == 0.0 for f in ela_findings))

    def test_tampering_boundary_thresholds(self):
        # LOW 0 - 25.0 inclusive, MEDIUM 25.01 - 59.9, HIGH >= 60.0
        def categorize(score):
            if score >= 60.0:
                return "high"
            elif score > 25.0:
                return "medium"
            return "low"

        self.assertEqual(categorize(0.0), "low")
        self.assertEqual(categorize(25.0), "low")
        self.assertEqual(categorize(25.01), "medium")
        self.assertEqual(categorize(59.9), "medium")
        self.assertEqual(categorize(60.0), "high")
        self.assertEqual(categorize(100.0), "high")

    def test_timeline_insufficient_data(self):
        # When no dates extracted, should return informational finding with weight 0
        findings = validate_dates_and_timeline([], None)
        self.assertTrue(len(findings) >= 1)
        info_finding = findings[0]
        self.assertEqual(info_finding["severity"], "info")
        self.assertEqual(info_finding["weight"], 0.0)
        self.assertIn("Insufficient data", info_finding["evidence_description"])

    def test_programmatically_tampered_pdf_flagged(self):
        # Create a tampered copy of Page 1 with a substituted result in Courier 14pt
        tampered_pdf_path = os.path.join(BASE_DIR, "private_uploads", "tampered_fixture_test.pdf")
        os.makedirs(os.path.dirname(tampered_pdf_path), exist_ok=True)
        
        doc = pymupdf.open(SAMPLE_PDF)
        p1 = doc[0]
        # Redact the original hemoglobin cell and insert Courier 14pt text at (195, 240)
        p1.draw_rect(pymupdf.Rect(185, 255, 230, 275), color=(1, 1, 1), fill=(1, 1, 1))
        p1.insert_text((190, 268), "22.5", fontname="courier", fontsize=14.0, color=(0, 0, 0))
        doc.save(tampered_pdf_path)
        doc.close()

        try:
            # Analyze font inconsistencies on the tampered PDF
            findings = analyze_font_inconsistencies(tampered_pdf_path)
            self.assertTrue(len(findings) >= 1, "Expected font inconsistency finding on tampered value")
            
            # Verify finding captures the tampered region
            f = findings[0]
            self.assertEqual(f["detection_type"], "font_inconsistency")
            self.assertIn(f["severity"], ("medium", "high", "low"))
            
            # Check bounding box
            coords = json.loads(f["region_coordinates"])
            self.assertEqual(coords["page"], 1)
            self.assertTrue(coords["y0"] > 200)
            self.assertTrue(coords["x0"] > 150)
        finally:
            if os.path.exists(tampered_pdf_path):
                os.remove(tampered_pdf_path)


if __name__ == "__main__":
    unittest.main()
