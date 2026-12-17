import os
import sys
import io
import json
import unittest
from unittest.mock import MagicMock
from datetime import datetime, timedelta
from PIL import Image, ImageDraw

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import pymupdf
from flask import Flask
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import (
    MedicalDocument,
    ExtractedField,
    DuplicateRecord,
    TamperRecord,
    FieldCorrectionHistory,
    VerificationCase,
    DocumentVersion,
)
from models.qr_verification import DocumentDigitalCertificate
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from services.qr_verification_service import issue_digital_certificate
from services.tampering_detector import (
    parse_pdf_date_str,
    parse_clinical_date,
    analyze_pdf_metadata,
    analyze_image_metadata,
    analyze_font_inconsistencies,
    analyze_suspicious_text_modifications,
    analyze_image_ela,
    analyze_digital_signatures,
    compute_file_sha256,
    compare_forensic_documents,
    record_document_version,
    get_document_version_history,
    validate_dates_and_timeline,
    generate_annotated_preview,
    run_tampering_rules_engine,
)


def create_clean_pdf(file_path: str):
    """Creates a normal authentic-like PDF."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "METRO CLINICAL PATHOLOGY", fontsize=14)
    page.insert_text((50, 80), "Patient Name: Ramesh Sharma", fontsize=10)
    page.insert_text((50, 100), "Fasting Glucose: 95 mg/dL (Ref: 70 - 100)", fontsize=10)
    page.insert_text((50, 120), "Diagnosis: Normal report.", fontsize=10)
    doc.set_metadata({
        "creator": "HospitalLIS v4.2",
        "producer": "Certified Lab Engine",
        "creationDate": "D:20261114100000",
        "modDate": "D:20261114100000",
    })
    doc.save(file_path)
    doc.close()


def create_chronology_tampered_pdf(file_path: str):
    """Creates a PDF with inverted chronology (ModDate earlier than CreationDate)."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "ALTERED PATHOLOGY REPORT", fontsize=14)
    page.insert_text((50, 80), "Fasting Glucose: 195 mg/dL", fontsize=10)
    doc.set_metadata({
        "creator": "Canva Document Editor",
        "producer": "pdf-lib 1.4",
        "creationDate": "D:20261115120000",
        "modDate": "D:20261110120000",  # ModDate 5 days BEFORE CreationDate!
    })
    doc.save(file_path)
    doc.close()


def create_font_tampered_pdf(file_path: str):
    """Creates a PDF with font divergence on a numerical result."""
    doc = pymupdf.open()
    page = doc.new_page()
    # Dominant body text in default Helvetica
    page.insert_text((50, 40), "NATIONAL DIAGNOSTIC SERVICES REPORT", fontname="helv", fontsize=12)
    page.insert_text((50, 60), "Patient: Rajesh Verma | Sample Date: 12/11/2026", fontname="helv", fontsize=10)
    page.insert_text((50, 80), "Doctor: Dr. Sunil Rao | Test: Lipid Profile", fontname="helv", fontsize=10)
    page.insert_text((50, 100), "Total Cholesterol normal range is below 200 mg/dL", fontname="helv", fontsize=10)
    page.insert_text((50, 120), "Fasting Blood Sugar routine biochemical analysis", fontname="helv", fontsize=10)
    page.insert_text((50, 140), "Serum Creatinine normal kidney function standard test", fontname="helv", fontsize=10)
    # Spliced/altered numerical value with divergent font and size
    page.insert_text((50, 170), "240 mg/dL", fontname="cour", fontsize=14)
    doc.save(file_path)
    doc.close()


class TamperingDetectionTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.upload_dir = os.path.join(PROJECT_ROOT, "test_tamper_uploads_tmp")
        os.makedirs(self.upload_dir, exist_ok=True)

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "test-tamper-secret-key"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        self.app.config["UPLOAD_FOLDER"] = self.upload_dir

        db.init_app(self.app)
        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(dup_bp)
        self.app.register_blueprint(tamper_bp)

        @self.app.route("/")
        def home():
            return "Home Portal"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Users
            self.admin = User(
                username="admin_forensic",
                email="admin_f@test.com",
                role="admin",
                full_name="Forensic Admin",
                is_active=True,
            )
            self.admin.set_password("AdminPass123!")
            db.session.add(self.admin)

            self.reviewer = User(
                username="reviewer_forensic",
                email="reviewer_f@test.com",
                role="reviewer",
                full_name="Forensic Reviewer",
                is_active=True,
            )
            self.reviewer.set_password("ReviewerPass123!")
            db.session.add(self.reviewer)

            self.patient_a = User(
                username="patient_fa",
                email="patient_fa@test.com",
                role="patient",
                full_name="Patient Alpha",
                is_active=True,
            )
            self.patient_a.set_password("PatientPass123!")
            db.session.add(self.patient_a)

            self.patient_b = User(
                username="patient_fb",
                email="patient_fb@test.com",
                role="patient",
                full_name="Patient Beta",
                is_active=True,
            )
            self.patient_b.set_password("PatientPass123!")
            db.session.add(self.patient_b)

            db.session.commit()

            # Seed Patients
            self.pat_rec_a = Patient(
                user_id=self.patient_a.user_id,
                global_pid="MT-P-TAMP-1",
                full_name="Patient Alpha",
            )
            self.pat_rec_b = Patient(
                user_id=self.patient_b.user_id,
                global_pid="MT-P-TAMP-2",
                full_name="Patient Beta",
            )
            db.session.add_all([self.pat_rec_a, self.pat_rec_b])
            db.session.commit()

            self.admin_id = self.admin.user_id
            self.reviewer_id = self.reviewer.user_id
            self.patient_a_uid = self.patient_a.user_id
            self.patient_b_uid = self.patient_b.user_id
            self.pat_a_pid = self.pat_rec_a.patient_id
            self.pat_b_pid = self.pat_rec_b.patient_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

        if os.path.exists(self.upload_dir):
            for root, dirs, files in os.walk(self.upload_dir, topdown=False):
                for f in files:
                    try:
                        os.remove(os.path.join(root, f))
                    except Exception:
                        pass
                for d in dirs:
                    try:
                        os.rmdir(os.path.join(root, d))
                    except Exception:
                        pass
            try:
                os.rmdir(self.upload_dir)
            except Exception:
                pass

    def test_01_pdf_normal_and_suspicious_metadata_chronology(self):
        """Tests normal PDF metadata vs inverted chronological tampering and editor software flags."""
        clean_pdf_path = os.path.join(self.upload_dir, "clean_report.pdf")
        create_clean_pdf(clean_pdf_path)

        clean_findings = analyze_pdf_metadata(clean_pdf_path)
        # Clean document should have 0 high-severity chronological findings
        high_clean = [f for f in clean_findings if f["severity"] == "high"]
        self.assertEqual(len(high_clean), 0)

        # Inverted chronology & suspicious creator
        tampered_pdf_path = os.path.join(self.upload_dir, "tampered_chronology.pdf")
        create_chronology_tampered_pdf(tampered_pdf_path)

        tampered_findings = analyze_pdf_metadata(tampered_pdf_path)
        rule_ids = [f["rule_id"] for f in tampered_findings]

        # Should detect RULE_TECH_01 (inverted chronology) and RULE_TECH_02 (Canva / pdf-lib)
        self.assertIn("RULE_TECH_01", rule_ids)
        self.assertIn("RULE_TECH_02", rule_ids)

        # Check evidence description
        chrono_finding = next(f for f in tampered_findings if f["rule_id"] == "RULE_TECH_01")
        self.assertEqual(chrono_finding["severity"], "high")
        self.assertIn("Chronological Inconsistency", chrono_finding["evidence_description"])

    def test_02_font_inconsistency_and_coordinates(self):
        """Tests detection of font/size variation on critical values and bounding box coordinate recording."""
        font_pdf_path = os.path.join(self.upload_dir, "font_tampered.pdf")
        create_font_tampered_pdf(font_pdf_path)

        font_findings = analyze_font_inconsistencies(font_pdf_path)
        self.assertGreaterEqual(len(font_findings), 1)

        f0 = font_findings[0]
        self.assertEqual(f0["detection_type"], "font_inconsistency")
        self.assertIsNotNone(f0["region_coordinates"])

        coords = json.loads(f0["region_coordinates"])
        self.assertIn("x0", coords)
        self.assertIn("y0", coords)
        self.assertIn("x1", coords)
        self.assertIn("y1", coords)
        self.assertGreater(coords["x1"], coords["x0"])

    def test_03_image_ela_analysis_and_file_preservation(self):
        """Tests Error Level Analysis (ELA) generation and original file preservation."""
        # Create an in-memory original test image
        img_path = os.path.join(self.upload_dir, "test_report_scan.png")
        orig_img = Image.new("RGB", (300, 200), color=(240, 240, 240))
        d = ImageDraw.Draw(orig_img)
        d.text((20, 20), "APOLLO CLINIC - ORIGINAL", fill=(0, 0, 0))
        orig_img.save(img_path, "PNG")

        orig_bytes_before = open(img_path, "rb").read()

        ela_dir = os.path.join(self.upload_dir, "ela_analysis")
        rel_path, findings = analyze_image_ela(img_path, ela_dir, doc_id=42)

        self.assertIsNotNone(rel_path)
        self.assertGreaterEqual(len(findings), 1)

        # Verify generated ELA file exists on disk
        ela_disk_path = os.path.join(self.upload_dir, rel_path)
        self.assertTrue(os.path.exists(ela_disk_path))

        # CRITICAL: Verify the original file was strictly preserved and unmodified
        orig_bytes_after = open(img_path, "rb").read()
        self.assertEqual(orig_bytes_before, orig_bytes_after)

    def test_04_date_and_timeline_validation(self):
        """Tests impossible chronological date sequences, future dates, and safe missing date handling."""
        now = datetime.utcnow()

        # 1. Impossible Sequence: Result date before Sample date
        field_sample = ExtractedField(field_category="date", field_name="sample_collection_date", extracted_value="15/11/2026")
        field_report = ExtractedField(field_category="date", field_name="report_date", extracted_value="10/11/2026")  # 5 days earlier!

        findings_seq = validate_dates_and_timeline([field_sample, field_report], now)
        rule_ids = [f["rule_id"] for f in findings_seq]
        self.assertIn("RULE_TIME_01", rule_ids)
        self.assertEqual(findings_seq[0]["severity"], "high")

        # 2. Future Date Anomaly (Report date in year 2099)
        field_future = ExtractedField(field_category="date", field_name="report_date", extracted_value="15/11/2099")
        findings_future = validate_dates_and_timeline([field_future], now)
        self.assertEqual(len(findings_future), 1)
        self.assertEqual(findings_future[0]["rule_id"], "RULE_TIME_02")

        # 3. Missing/Invalid dates handled safely without exception
        field_garbage = ExtractedField(field_category="date", field_name="report_date", extracted_value="Unreadable OCR text")
        findings_safe = validate_dates_and_timeline([field_garbage], now)
        self.assertEqual(len(findings_safe), 0)  # Safe graceful skip

    def test_05_tampering_rules_engine_duplicate_reuse_and_db_storage(self):
        """Tests full rules engine orchestration, Module 3 duplicate evidence reuse, and database persistence."""
        with self.app.app_context():
            # Setup Doc 1
            doc1_path = os.path.join(self.upload_dir, "doc1.pdf")
            create_chronology_tampered_pdf(doc1_path)

            doc1 = MedicalDocument(
                patient_id=self.pat_a_pid,
                uploader_id=self.patient_a_uid,
                original_filename="doc1.pdf",
                stored_filename="doc1.pdf",
                file_path=doc1_path,
                file_size_bytes=2000,
                mime_type="application/pdf",
                sha256_hash="hash_alpha",
                upload_timestamp=datetime.utcnow(),
            )
            # Setup Doc 2
            doc2 = MedicalDocument(
                patient_id=self.pat_b_pid,
                uploader_id=self.patient_b_uid,
                original_filename="doc2.pdf",
                stored_filename="doc2.pdf",
                file_path=doc1_path,
                file_size_bytes=2000,
                mime_type="application/pdf",
                sha256_hash="hash_alpha",
                upload_timestamp=datetime.utcnow(),
            )
            db.session.add_all([doc1, doc2])
            db.session.commit()

            # Seed a Cross-Patient Duplicate collision from Module 3
            dup_rec = DuplicateRecord(
                document_id=doc1.document_id,
                matched_document_id=doc2.document_id,
                match_type="exact_sha256",
                similarity_percentage=100.0,
                is_cross_patient_duplicate=True,
                evidence_text="Cross-patient SHA256 collision test",
            )
            db.session.add(dup_rec)
            db.session.commit()

            # Execute rules engine for doc1
            result = run_tampering_rules_engine(doc1.document_id)

            self.assertEqual(result["document_id"], doc1.document_id)
            self.assertEqual(result["tamper_risk_level"], "high")  # Should be HIGH risk due to cross-patient collision + metadata
            self.assertGreaterEqual(result["tamper_risk_score"], 60.0)

            # Verify TamperRecord rows created in database
            records = TamperRecord.query.filter_by(document_id=doc1.document_id).all()
            self.assertGreaterEqual(len(records), 2)

            types = [r.detection_type for r in records]
            self.assertIn("duplicate_collision", types)
            self.assertIn("pdf_metadata", types)

            # Check that MedicalDocument table was updated with risk columns
            updated_doc = db.session.get(MedicalDocument, doc1.document_id)
            self.assertEqual(updated_doc.tamper_risk_level, "high")
            self.assertIsNotNone(updated_doc.tamper_scan_timestamp)

    def test_06_rbac_access_control_and_reviewer_status_update(self):
        """Tests that unauthorized users cannot inspect reports, and only Reviewers/Admins can update status."""
        with self.app.app_context():
            doc_path = os.path.join(self.upload_dir, "doc_rbac.pdf")
            create_clean_pdf(doc_path)

            doc = MedicalDocument(
                patient_id=self.pat_a_pid,
                uploader_id=self.patient_a_uid,
                original_filename="doc_rbac.pdf",
                stored_filename="doc_rbac.pdf",
                file_path=doc_path,
                file_size_bytes=1500,
                mime_type="application/pdf",
                sha256_hash="hash_rbac_tamper",
            )
            db.session.add(doc)
            db.session.commit()

            t_rec = TamperRecord(
                document_id=doc.document_id,
                detection_type="pdf_metadata",
                severity="medium",
                confidence_score=0.8,
                evidence_description="Test indicator",
                analysis_status="flagged",
            )
            db.session.add(t_rec)
            db.session.commit()
            t_rec_id = t_rec.tamper_id
            doc_id = doc.document_id

        # 1. Anonymous user cannot access /tampering/<doc_id>
        resp = self.client.get(f"/tampering/{doc_id}")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/auth/login", resp.location)

        # 2. Patient B cannot inspect Patient A's tampering report (Access Denied)
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_b_uid
            sess["role"] = "patient"
            sess["username"] = "patient_fb"

        resp_denied = self.client.get(f"/tampering/{doc_id}")
        self.assertEqual(resp_denied.status_code, 403)

        # 3. Patient B cannot update status
        resp_post_fail = self.client.post(
            f"/tampering/record/{t_rec_id}/status",
            data={"status": "dismissed"},
            follow_redirects=False,
        )
        self.assertIn(resp_post_fail.status_code, (302, 403))
        with self.app.app_context():
            check_rec = db.session.get(TamperRecord, t_rec_id)
            self.assertEqual(check_rec.analysis_status, "flagged")  # Unchanged!

        # 4. Reviewer can view and update indicator status
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "reviewer_forensic"

        resp_rev_get = self.client.get(f"/tampering/{doc_id}")
        self.assertEqual(resp_rev_get.status_code, 200)
        self.assertIn(b"Document Tampering", resp_rev_get.data)

        resp_rev_post = self.client.post(
            f"/tampering/record/{t_rec_id}/status",
            data={"status": "reviewed", "notes": "Audited by compliance."},
            follow_redirects=False,
        )
        self.assertEqual(resp_rev_post.status_code, 302)

        with self.app.app_context():
            check_rec = db.session.get(TamperRecord, t_rec_id)
            self.assertEqual(check_rec.analysis_status, "reviewed")

    def test_07_image_metadata_and_suspicious_text_modifications(self):
        """Tests raster EXIF/PNG metadata tampering indicators and PDF white-out / hidden text detection."""
        from PIL import PngImagePlugin

        # 1. PNG Image with editor Software chunk
        png_path = os.path.join(self.upload_dir, "edited_scan.png")
        img = Image.new("RGB", (400, 200), color=(255, 255, 255))
        meta = PngImagePlugin.PngInfo()
        meta.add_text("Software", "Adobe Photoshop CC 2026")
        img.save(png_path, "PNG", pnginfo=meta)

        img_findings = analyze_image_metadata(png_path)
        self.assertTrue(
            any(f["rule_id"] == "RULE_IMG_META_01" and f["detection_type"] == "image_metadata" for f in img_findings),
            f"Expected RULE_IMG_META_01, got: {img_findings}",
        )

        # 2. JPEG with inverted EXIF chronology (DateTime < DateTimeOriginal)
        jpg_path = os.path.join(self.upload_dir, "exif_spoof.jpg")
        exif = Image.Exif()
        exif[0x0131] = "GIMP 2.10"
        exif[0x9003] = "2026:11:20 14:00:00"  # DateTimeOriginal
        exif[0x0132] = "2026:11:18 09:00:00"  # DateTime (2 days BEFORE original!)
        img.save(jpg_path, "JPEG", exif=exif)

        jpg_findings = analyze_image_metadata(jpg_path)
        jpg_rules = {f["rule_id"] for f in jpg_findings}
        self.assertIn("RULE_IMG_META_01", jpg_rules)
        self.assertIn("RULE_IMG_META_02", jpg_rules)

        # 3. PDF with white-out overlay box covering text AND microscopic hidden text
        patched_pdf = os.path.join(self.upload_dir, "patched_text.pdf")
        pdoc = pymupdf.open()
        page = pdoc.new_page()
        page.insert_text((80, 150), "Fasting Blood Sugar: 185 mg/dL", fontsize=11)
        # Localized white-out patch overlapping the text box
        page.draw_rect(pymupdf.Rect(75, 138, 220, 160), fill=(1, 1, 1), color=(1, 1, 1))
        page.insert_text((80, 150), "92 mg/dL", fontsize=11)
        # Microscopic hidden span
        page.insert_text((80, 220), "HIDDEN_INJECTION_TOKEN", fontsize=2.0)
        pdoc.save(patched_pdf)
        pdoc.close()

        text_mod_findings = analyze_suspicious_text_modifications(patched_pdf)
        tm_rules = {f["rule_id"] for f in text_mod_findings}
        self.assertIn("RULE_TEXT_MOD_01_P1", tm_rules)
        self.assertIn("RULE_TEXT_MOD_02_P1", tm_rules)

    def test_08_digital_signatures_hash_comparison_and_version_history(self):
        """
        Tests cryptographic SHA-256 verification, digital signature validation,
        original vs modified forensic comparison, and Document Version History.
        """
        with self.app.app_context():
            orig_path = os.path.join(self.upload_dir, "orig_signed.pdf")
            mod_path = os.path.join(self.upload_dir, "mod_unsigned.pdf")
            create_clean_pdf(orig_path)

            # Append synthetic /Type /Sig /ByteRange marker to simulate embedded PDF signature object
            with open(orig_path, "rb") as f:
                raw = f.read()
            with open(orig_path, "wb") as f:
                f.write(raw + b"\n% /Type /Sig /ByteRange [0 100 200 50]\n")

            create_chronology_tampered_pdf(mod_path)
            orig_sha = compute_file_sha256(orig_path)
            mod_sha = compute_file_sha256(mod_path)

            doc_orig = MedicalDocument(
                patient_id=self.pat_a_pid,
                uploader_id=self.patient_a_uid,
                original_filename="lab_report_v1.pdf",
                stored_filename="lab_report_v1.pdf",
                file_path=orig_path,
                file_size_bytes=os.path.getsize(orig_path),
                mime_type="application/pdf",
                sha256_hash=orig_sha,
                phash="a1b2c3d4e5f60708",
                extracted_text_raw="METRO CLINICAL PATHOLOGY\nFasting Glucose: 95 mg/dL\nDiagnosis: Normal report.",
            )
            doc_mod = MedicalDocument(
                patient_id=self.pat_a_pid,
                uploader_id=self.patient_a_uid,
                original_filename="lab_report_v2_edited.pdf",
                stored_filename="lab_report_v2_edited.pdf",
                file_path=mod_path,
                file_size_bytes=os.path.getsize(mod_path),
                mime_type="application/pdf",
                sha256_hash=mod_sha,
                phash="a1b2c3d4e5f60709",
                extracted_text_raw="ALTERED PATHOLOGY REPORT\nFasting Glucose: 195 mg/dL\nDiagnosis: Elevated glucose.",
            )
            db.session.add_all([doc_orig, doc_mod])
            db.session.commit()

            # Issue MediTrust digital certificate for original document
            cert_res = issue_digital_certificate(doc_orig.document_id)
            self.assertTrue(cert_res.get("success"))

            # Run tampering rules engine (auto-records DocumentVersion)
            res_orig = run_tampering_rules_engine(doc_orig.document_id)
            res_mod = run_tampering_rules_engine(doc_mod.document_id)
            self.assertTrue(res_orig["signature_summary"]["hash_verified"])
            self.assertTrue(res_orig["signature_summary"]["pdf_signed"])
            self.assertTrue(res_orig["signature_summary"]["certificate_valid"])

            # Verify tampering detection on byte-modified file whose stored sha256 disagrees
            doc_mod.sha256_hash = "0" * 64
            db.session.commit()
            sig_bad, sig_findings = analyze_digital_signatures(doc_mod)
            self.assertFalse(sig_bad["hash_verified"])
            self.assertTrue(any(f["rule_id"] == "RULE_HASH_MISMATCH" for f in sig_findings))
            doc_mod.sha256_hash = mod_sha
            db.session.commit()

            # Add FieldCorrectionHistory and DuplicateRecord link for Version History test
            fld = ExtractedField(
                document_id=doc_mod.document_id,
                field_category="lab_test",
                field_name="fasting_glucose",
                field_label="Fasting Glucose",
                extracted_value="195",
                corrected_value="95",
                is_corrected=True,
            )
            db.session.add(fld)
            db.session.flush()
            db.session.add(FieldCorrectionHistory(
                field_id=fld.field_id,
                old_value="195",
                new_value="95",
                changed_by=self.reviewer_id,
                reason="Reviewer audit fix",
            ))
            db.session.add(DuplicateRecord(
                document_id=doc_mod.document_id,
                matched_document_id=doc_orig.document_id,
                match_type="near_duplicate_similarity",
                similarity_percentage=78.5,
                is_cross_patient_duplicate=False,
            ))
            db.session.commit()

            # Original vs Modified forensic comparison
            comp = compare_forensic_documents(doc_orig.document_id, doc_mod.document_id)
            self.assertFalse(comp["sha256_identical"])
            self.assertEqual(comp["phash_hamming_distance"], 1)
            self.assertGreater(len(comp["text_diff"]), 0)
            self.assertGreater(len(comp["field_diffs"]), 0)

            versions = get_document_version_history(doc_mod.document_id)
            event_types = {v["event_type"] for v in versions}
            self.assertIn("forensic_scan", event_types)
            self.assertIn("field_correction", event_types)
            self.assertIn("linked_revision", event_types)

            orig_id = doc_orig.document_id
            mod_id = doc_mod.document_id

        # HTTP route verification as reviewer (including preview route bugfix!)
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "reviewer_forensic"

        self.assertEqual(self.client.get(f"/tampering/{mod_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/tampering/preview/{mod_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/tampering/compare/{orig_id}/{mod_id}").status_code, 200)

        ver_api = self.client.get(f"/tampering/api/{mod_id}/versions")
        self.assertEqual(ver_api.status_code, 200)
        self.assertTrue(ver_api.get_json()["success"])
        self.assertGreaterEqual(len(ver_api.get_json()["versions"]), 3)


if __name__ == "__main__":
    unittest.main()
