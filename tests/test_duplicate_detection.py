import os
import sys
import io
import unittest
from unittest.mock import MagicMock
from datetime import datetime
from PIL import Image, ImageDraw

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from flask import Flask
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, DuplicateRecord, TamperRecord
from models.insurance import InsuranceClaim
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from services.document_service import save_and_ingest_document, process_medical_document
from services.duplicate_detector import (
    compute_document_phash,
    run_exact_hash_check,
    run_phash_check,
    run_text_similarity_check,
    run_report_number_duplicate_check,
    run_patient_duplicate_check,
    run_near_duplicate_check,
    detect_duplicate_insurance_documents,
    detect_duplicate_insurance_claims,
    run_multi_modal_duplicate_scan,
)


def create_sample_pdf(title="PATHOLOGY LAB REPORT", patient_name="Ramesh Sharma", test_val="98 mg/dL"):
    """Creates a sample PDF for duplicate testing."""
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(100, 750, title)
    c.setFont("Helvetica", 10)
    c.drawString(100, 730, f"Patient Name: {patient_name}")
    c.drawString(100, 715, "Doctor: Dr. Ramesh Kulkarni | Reg: MCI-3321")
    c.drawString(100, 700, "Date: 12/11/2026")
    c.drawString(100, 680, f"Fasting Blood Sugar: {test_val} (Ref: 70 - 100)")
    c.drawString(100, 665, "HbA1c: 5.4 % (Ref: 4.0 - 5.6)")
    c.drawString(100, 650, "Diagnosis: Normal glycemic index.")
    c.save()
    buffer.seek(0)
    return buffer


def create_sample_image(text="METRO CLINIC REPORT", patient_name="John Doe"):
    """Creates a sample PNG image report."""
    img = Image.new("RGB", (500, 350), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 20), text, fill=(0, 0, 0))
    draw.text((20, 50), f"Patient: {patient_name}", fill=(0, 0, 0))
    draw.text((20, 80), "Hemoglobin: 14.2 g/dL (Ref: 12.0 - 17.5)", fill=(0, 0, 0))
    draw.text((20, 110), "Creatinine: 0.9 mg/dL (Ref: 0.6 - 1.2)", fill=(0, 0, 0))
    draw.text((20, 140), "Status: Normal findings", fill=(0, 0, 0))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


class DuplicateDetectionTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.upload_dir = os.path.join(PROJECT_ROOT, "test_dup_uploads_tmp")
        os.makedirs(self.upload_dir, exist_ok=True)

        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "test-secret-duplicate-detect"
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

        @self.app.route("/dashboard")
        def dashboard():
            return "Dashboard"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Seed Test Users
            self.admin = User(
                username="admin_user",
                email="admin@test.com",
                role="admin",
                full_name="Admin Administrator",
                is_active=True,
            )
            self.admin.set_password("AdminPass123!")
            db.session.add(self.admin)

            self.reviewer = User(
                username="reviewer_user",
                email="reviewer@test.com",
                role="reviewer",
                full_name="Compliance Reviewer",
                is_active=True,
            )
            self.reviewer.set_password("ReviewerPass123!")
            db.session.add(self.reviewer)

            self.patient_a_user = User(
                username="patient_a",
                email="patient_a@test.com",
                role="patient",
                full_name="Patient Alpha",
                is_active=True,
            )
            self.patient_a_user.set_password("PatientPass123!")
            db.session.add(self.patient_a_user)

            self.patient_b_user = User(
                username="patient_b",
                email="patient_b@test.com",
                role="patient",
                full_name="Patient Beta",
                is_active=True,
            )
            self.patient_b_user.set_password("PatientPass123!")
            db.session.add(self.patient_b_user)

            db.session.commit()

            # Seed Patients
            self.patient_a = Patient(
                user_id=self.patient_a_user.user_id,
                global_pid="MT-P-AAAA1111",
                full_name="Patient Alpha",
            )
            self.patient_b = Patient(
                user_id=self.patient_b_user.user_id,
                global_pid="MT-P-BBBB2222",
                full_name="Patient Beta",
            )
            db.session.add_all([self.patient_a, self.patient_b])
            db.session.commit()

            # Cache IDs
            self.admin_id = self.admin.user_id
            self.reviewer_id = self.reviewer.user_id
            self.patient_a_uid = self.patient_a_user.user_id
            self.patient_b_uid = self.patient_b_user.user_id
            self.patient_a_pid = self.patient_a.patient_id
            self.patient_b_pid = self.patient_b.patient_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

        # Clean upload temp files
        if os.path.exists(self.upload_dir):
            for f in os.listdir(self.upload_dir):
                try:
                    os.remove(os.path.join(self.upload_dir, f))
                except Exception:
                    pass
            try:
                os.rmdir(self.upload_dir)
            except Exception:
                pass

    def test_01_exact_sha256_duplicate_detection(self):
        """Tests cryptographic SHA-256 duplicate detection and cross-patient flag."""
        with self.app.app_context():
            user_a = db.session.get(User, self.patient_a_uid)
            user_b = db.session.get(User, self.patient_b_uid)

            # Document 1: uploaded by Patient A
            pdf_bytes_1 = create_sample_pdf(patient_name="Original Report").getvalue()
            storage_1 = MagicMock()
            storage_1.filename = "report_alpha.pdf"
            storage_1.read.return_value = pdf_bytes_1
            storage_1.seek = MagicMock()

            doc_1 = save_and_ingest_document(
                uploader=user_a,
                file_storage=storage_1,
                upload_folder=self.upload_dir,
                patient_id=self.patient_a_pid,
            )
            self.assertIsNotNone(doc_1.sha256_hash)

            # Document 2: identical file uploaded by Patient B (Cross-Patient Collision)
            storage_2 = MagicMock()
            storage_2.filename = "report_copy.pdf"
            storage_2.read.return_value = pdf_bytes_1  # Exact same bytes
            storage_2.seek = MagicMock()

            doc_2 = save_and_ingest_document(
                uploader=user_b,
                file_storage=storage_2,
                upload_folder=self.upload_dir,
                patient_id=self.patient_b_pid,
            )
            self.assertEqual(doc_1.sha256_hash, doc_2.sha256_hash)

            # Run exact hash check on doc_2
            exact_matches = run_exact_hash_check(doc_2)
            self.assertEqual(len(exact_matches), 1)
            match = exact_matches[0]
            self.assertEqual(match["matched_document_id"], doc_1.document_id)
            self.assertEqual(match["match_type"], "exact_sha256")
            self.assertEqual(match["similarity_percentage"], 100.0)
            self.assertTrue(match["is_cross_patient_duplicate"])
            self.assertIn("CRITICAL: Cross-patient submission detected", match["evidence_text"])

    def test_02_perceptual_image_hashing_phash(self):
        """Tests perceptual hashing (pHash) on visually identical / resized images."""
        with self.app.app_context():
            user_a = db.session.get(User, self.patient_a_uid)

            # Original Image (500x350)
            img1 = Image.new("RGB", (500, 350), color=(255, 255, 255))
            d1 = ImageDraw.Draw(img1)
            d1.text((30, 30), "CITY CLINICAL LABORATORY REPORT", fill=(0, 0, 0))
            d1.text((30, 70), "Test: Complete Blood Count", fill=(0, 0, 0))
            d1.text((30, 110), "Hemoglobin: 14.5 g/dL", fill=(0, 0, 0))

            path1 = os.path.join(self.upload_dir, "original_report.png")
            img1.save(path1, "PNG")

            # Resized copy (300x210) simulating re-compression or screenshot
            img2 = img1.resize((300, 210), Image.Resampling.LANCZOS)
            path2 = os.path.join(self.upload_dir, "resized_copy.png")
            img2.save(path2, "PNG")

            phash1 = compute_document_phash(path1)
            phash2 = compute_document_phash(path2)

            self.assertIsNotNone(phash1)
            self.assertIsNotNone(phash2)

            # Calculate Hamming distance between pHash
            import imagehash
            h1 = imagehash.hex_to_hash(phash1)
            h2 = imagehash.hex_to_hash(phash2)
            dist = h1 - h2
            self.assertLessEqual(dist, 4)  # Very close distance for resized copies

            # Verify through DB model
            doc1 = MedicalDocument(
                patient_id=self.patient_a_pid,
                uploader_id=user_a.user_id,
                original_filename="original.png",
                stored_filename="original.png",
                file_path=path1,
                file_size_bytes=1000,
                mime_type="image/png",
                sha256_hash="hash_orig",
                phash=phash1,
            )
            doc2 = MedicalDocument(
                patient_id=self.patient_b_pid,
                uploader_id=self.patient_b_uid,
                original_filename="resized.png",
                stored_filename="resized.png",
                file_path=path2,
                file_size_bytes=800,
                mime_type="image/png",
                sha256_hash="hash_resized",  # Different SHA-256 due to compression/resize
                phash=phash2,
            )
            db.session.add_all([doc1, doc2])
            db.session.commit()

            matches = run_phash_check(doc2, max_hamming_distance=10)
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["matched_document_id"], doc1.document_id)
            self.assertEqual(matches[0]["match_type"], "perceptual_image_hash")
            self.assertGreaterEqual(matches[0]["similarity_percentage"], 85.0)
            self.assertTrue(matches[0]["is_cross_patient_duplicate"])

    def test_03_tfidf_text_similarity(self):
        """Tests TF-IDF Cosine Similarity on near-identical medical report text."""
        with self.app.app_context():
            doc1 = MedicalDocument(
                patient_id=self.patient_a_pid,
                uploader_id=self.patient_a_uid,
                original_filename="blood_test_a.pdf",
                stored_filename="blood_test_a.pdf",
                file_path=os.path.join(self.upload_dir, "doc1.pdf"),
                file_size_bytes=2000,
                mime_type="application/pdf",
                sha256_hash="sha_text_1",
                extracted_text_raw=(
                    "METRO PATHOLOGY CLINICAL LABORATORY\n"
                    "Hospital: Care Diagnostic Hospital\n"
                    "Patient Name: Suresh Kumar\n"
                    "Doctor: Dr. Ramesh Patil\n"
                    "Fasting Blood Sugar: 98 mg/dL (Reference Range: 70 - 100)\n"
                    "HbA1c: 5.4 % (Reference Range: 4.0 - 5.6)\n"
                    "Serum Creatinine: 0.9 mg/dL (Reference Range: 0.6 - 1.2)\n"
                    "Diagnosis: Normal routine biochemical profile. No diabetes."
                ),
            )

            # Doc 2 has different patient name and date, but identical clinical narrative
            doc2 = MedicalDocument(
                patient_id=self.patient_b_pid,
                uploader_id=self.patient_b_uid,
                original_filename="blood_test_b.pdf",
                stored_filename="blood_test_b.pdf",
                file_path=os.path.join(self.upload_dir, "doc2.pdf"),
                file_size_bytes=2050,
                mime_type="application/pdf",
                sha256_hash="sha_text_2",
                extracted_text_raw=(
                    "METRO PATHOLOGY CLINICAL LABORATORY\n"
                    "Hospital: Care Diagnostic Hospital\n"
                    "Patient Name: Ankit Verma\n"
                    "Doctor: Dr. Ramesh Patil\n"
                    "Fasting Blood Sugar: 98 mg/dL (Reference Range: 70 - 100)\n"
                    "HbA1c: 5.4 % (Reference Range: 4.0 - 5.6)\n"
                    "Serum Creatinine: 0.9 mg/dL (Reference Range: 0.6 - 1.2)\n"
                    "Diagnosis: Normal routine biochemical profile. No diabetes."
                ),
            )

            # Doc 3 is completely unrelated (Cardiology Discharge Summary)
            doc3 = MedicalDocument(
                patient_id=self.patient_a_pid,
                uploader_id=self.patient_a_uid,
                original_filename="discharge_summary.pdf",
                stored_filename="discharge_summary.pdf",
                file_path=os.path.join(self.upload_dir, "doc3.pdf"),
                file_size_bytes=3500,
                mime_type="application/pdf",
                sha256_hash="sha_text_3",
                extracted_text_raw=(
                    "CARDIOLOGY DISCHARGE SUMMARY\n"
                    "Patient underwent primary percutaneous coronary intervention (PCI) with stent.\n"
                    "Echocardiogram: Left ventricular ejection fraction (LVEF) 45%.\n"
                    "Medications: Aspirin 75mg, Clopidogrel 75mg, Atorvastatin 40mg.\n"
                    "Follow-up: 2 weeks at cardiac outpatient clinic."
                ),
            )

            db.session.add_all([doc1, doc2, doc3])
            db.session.commit()

            matches = run_text_similarity_check(doc2, similarity_threshold=0.80)
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["matched_document_id"], doc1.document_id)
            self.assertGreaterEqual(matches[0]["similarity_percentage"], 80.0)
            self.assertTrue(matches[0]["is_cross_patient_duplicate"])

            # Verify doc3 (cardiology) does NOT match doc1 or doc2
            matches_doc3 = run_text_similarity_check(doc3, similarity_threshold=0.70)
            self.assertEqual(len(matches_doc3), 0)

    def test_04_multi_modal_scan_and_deduplication(self):
        """Tests full multi_modal_duplicate_scan orchestration and unique row constraints."""
        with self.app.app_context():
            doc1 = MedicalDocument(
                patient_id=self.patient_a_pid,
                uploader_id=self.patient_a_uid,
                original_filename="doc_orig.pdf",
                stored_filename="doc_orig.pdf",
                file_path=os.path.join(self.upload_dir, "doc1.pdf"),
                file_size_bytes=1500,
                mime_type="application/pdf",
                sha256_hash="collision_hash_999",
                phash="1234567890abcdef",
                extracted_text_raw="Common medical report clinical lab findings.",
            )
            doc2 = MedicalDocument(
                patient_id=self.patient_b_pid,
                uploader_id=self.patient_b_uid,
                original_filename="doc_dup.pdf",
                stored_filename="doc_dup.pdf",
                file_path=os.path.join(self.upload_dir, "doc2.pdf"),
                file_size_bytes=1500,
                mime_type="application/pdf",
                sha256_hash="collision_hash_999",  # Exact SHA-256 match
                phash="1234567890abcdef",          # Exact pHash match
                extracted_text_raw="Common medical report clinical lab findings.", # Exact text
            )
            db.session.add_all([doc1, doc2])
            db.session.commit()

            # First scan
            records = run_multi_modal_duplicate_scan(doc2.document_id)
            self.assertGreaterEqual(len(records), 1)

            initial_count = DuplicateRecord.query.filter_by(document_id=doc2.document_id).count()

            # Second scan should update existing rows rather than throwing duplicate key error
            records_repeat = run_multi_modal_duplicate_scan(doc2.document_id)
            second_count = DuplicateRecord.query.filter_by(document_id=doc2.document_id).count()

            self.assertEqual(initial_count, second_count)

    def test_05_rbac_and_duplicate_access(self):
        """Tests RBAC access controls and reviewer status updating."""
        with self.app.app_context():
            doc1 = MedicalDocument(
                patient_id=self.patient_a_pid,
                uploader_id=self.patient_a_uid,
                original_filename="doc_a.pdf",
                stored_filename="doc_a.pdf",
                file_path=os.path.join(self.upload_dir, "doc_a.pdf"),
                file_size_bytes=1200,
                mime_type="application/pdf",
                sha256_hash="hash_rbac_1",
            )
            doc2 = MedicalDocument(
                patient_id=self.patient_b_pid,
                uploader_id=self.patient_b_uid,
                original_filename="doc_b.pdf",
                stored_filename="doc_b.pdf",
                file_path=os.path.join(self.upload_dir, "doc_b.pdf"),
                file_size_bytes=1200,
                mime_type="application/pdf",
                sha256_hash="hash_rbac_1",
            )
            db.session.add_all([doc1, doc2])
            db.session.commit()

            dup = DuplicateRecord(
                document_id=doc2.document_id,
                matched_document_id=doc1.document_id,
                match_type="exact_sha256",
                similarity_percentage=100.0,
                is_cross_patient_duplicate=True,
                evidence_text="Exact duplicate test",
                status="flagged",
            )
            db.session.add(dup)
            db.session.commit()
            dup_id = dup.dup_id

        # 1. Anonymous user cannot access /duplicates
        resp = self.client.get("/duplicates/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/auth/login", resp.location)

        # 2. Patient A can view /duplicates (because Patient A owns doc1)
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.patient_a_uid
            sess["role"] = "patient"
            sess["username"] = "patient_a"

        resp = self.client.get("/duplicates/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Multi-Modal Duplicate Detection", resp.data)

        # 3. Patient cannot update duplicate status (role restricted)
        resp_post = self.client.post(
            f"/duplicates/{dup_id}/status",
            data={"status": "dismissed", "notes": "I want to dismiss"},
            follow_redirects=False,
        )
        # Should redirect with access denied
        self.assertIn(resp_post.status_code, (302, 403))
        with self.app.app_context():
            check_dup = db.session.get(DuplicateRecord, dup_id)
            self.assertEqual(check_dup.status, "flagged")  # Unchanged!

        # 4. Reviewer can update duplicate status
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "reviewer_user"

        resp_rev = self.client.post(
            f"/duplicates/{dup_id}/status",
            data={"status": "reviewed", "notes": "Investigated by compliance team."},
            follow_redirects=False,
        )
        self.assertEqual(resp_rev.status_code, 302)

        with self.app.app_context():
            check_dup = db.session.get(DuplicateRecord, dup_id)
            self.assertEqual(check_dup.status, "reviewed")

        # 5. Reviewer can view detail comparison page
        resp_detail = self.client.get(f"/duplicates/{dup_id}")
        self.assertEqual(resp_detail.status_code, 200)
        self.assertIn(b"Forensic Match Record", resp_detail.data)

    def test_06_report_number_patient_and_near_duplicates(self):
        """
        Verify duplicate report number detection, patient-based duplicate detection,
        near-duplicate similarity (<80% text similarity), and modality filters on /duplicates/.
        """
        with self.app.app_context():
            # Create Doc A and Doc B with distinct hashes & filenames, same report_number & report_date
            doc_a = MedicalDocument(
                patient_id=self.patient_a_pid,
                uploader_id=self.patient_a_uid,
                document_type="lab_report",
                original_filename="apollo_a.pdf",
                stored_filename="apollo_a_stored.pdf",
                file_path=os.path.join(self.upload_dir, "apollo_a_stored.pdf"),
                sha256_hash="1" * 64,
                file_size_bytes=2048,
                mime_type="application/pdf",
                extracted_text_raw=(
                    "Apollo Diagnostics Complete Blood Count Hemoglobin 14.2 g/dL "
                    "WBC 6500 Platelets 240000 Serum Creatinine 0.9 mg/dL Fasting Sugar 96 mg/dL "
                    "Doctor Dr Anita Rao Verified Report LAB-2026-9988"
                ),
            )
            doc_b = MedicalDocument(
                patient_id=self.patient_a_pid,
                uploader_id=self.patient_a_uid,
                document_type="lab_report",
                original_filename="apollo_b.pdf",
                stored_filename="apollo_b_stored.pdf",
                file_path=os.path.join(self.upload_dir, "apollo_b_stored.pdf"),
                sha256_hash="2" * 64,
                file_size_bytes=2090,
                mime_type="application/pdf",
                extracted_text_raw=(
                    "Completely different lab template text header footer extra clinic notes "
                    "with separate summary section and lab remarks only."
                ),
            )
            doc_c_near = MedicalDocument(
                patient_id=self.patient_b_pid,
                uploader_id=self.patient_b_uid,
                document_type="lab_report",
                original_filename="apollo_near_variant.pdf",
                stored_filename="apollo_near_variant.pdf",
                file_path=os.path.join(self.upload_dir, "apollo_near_variant.pdf"),
                sha256_hash="3" * 64,
                file_size_bytes=2100,
                mime_type="application/pdf",
                # Shares ~73% vocabulary with doc_a so cosine sim falls in [0.65, 0.80)
                extracted_text_raw=(
                    "Apollo Diagnostics Complete Blood Count Hemoglobin 14.2 g/dL "
                    "WBC 6500 Platelets 240000 Serum Creatinine 0.9 mg/dL Fasting Sugar 96 mg/dL "
                    "Clinic Stamp Addendum"
                ),
            )
            db.session.add_all([doc_a, doc_b, doc_c_near])
            db.session.commit()

            # Add report_no and report_date fields for doc_a & doc_b
            db.session.add_all([
                ExtractedField(document_id=doc_a.document_id, field_category="report_info", field_name="report_no", field_label="Report Number", extracted_value="LAB-2026-9988", confidence=0.95),
                ExtractedField(document_id=doc_a.document_id, field_category="date", field_name="report_date", field_label="Report Date", extracted_value="2026-11-20", confidence=0.95),
                ExtractedField(document_id=doc_b.document_id, field_category="report_info", field_name="report_no", field_label="Report Number", extracted_value="LAB-2026-9988", confidence=0.95),
                ExtractedField(document_id=doc_b.document_id, field_category="date", field_name="report_date", field_label="Report Date", extracted_value="2026-11-20", confidence=0.95),
            ])
            db.session.commit()

            # 1. Duplicate report number check
            rep_matches = run_report_number_duplicate_check(doc_b)
            self.assertEqual(len(rep_matches), 1)
            self.assertEqual(rep_matches[0]["match_type"], "duplicate_report_number")
            self.assertEqual(rep_matches[0]["matched_document_id"], doc_a.document_id)

            # 2. Patient-based duplicate check (same patient + same doc type + same date)
            pat_matches = run_patient_duplicate_check(doc_b)
            self.assertEqual(len(pat_matches), 1)
            self.assertEqual(pat_matches[0]["match_type"], "patient_duplicate")
            self.assertFalse(pat_matches[0]["is_cross_patient_duplicate"])

            # 3. Near-duplicate check between doc_c_near and doc_a
            near_matches = run_near_duplicate_check(doc_c_near)
            self.assertTrue(
                any(m["match_type"] == "near_duplicate_similarity" and m["matched_document_id"] == doc_a.document_id for m in near_matches),
                f"Expected near-duplicate match with doc_a, got: {near_matches}"
            )

            # 4. Run full multi-modal scan on doc_b and doc_c_near
            run_multi_modal_duplicate_scan(doc_b.document_id)
            run_multi_modal_duplicate_scan(doc_c_near.document_id)

            stored_types = {r.match_type for r in DuplicateRecord.query.all()}
            self.assertIn("duplicate_report_number", stored_types)
            self.assertIn("patient_duplicate", stored_types)
            self.assertIn("near_duplicate_similarity", stored_types)

        # 5. Reviewer can filter /duplicates/ by new modalities
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "reviewer_user"

        for mtype in ("duplicate_report_number", "patient_duplicate", "near_duplicate_similarity"):
            resp = self.client.get(f"/duplicates/?match_type={mtype}")
            self.assertEqual(resp.status_code, 200)

    def test_07_insurance_document_and_claim_duplicates(self):
        """
        Verify duplicate insurance document detection (shared doc IDs and DuplicateRecord matches)
        and duplicate insurance claim detection via service helpers, UI route, and API endpoint.
        """
        with self.app.app_context():
            bill_doc_1 = MedicalDocument(
                patient_id=self.patient_a_pid,
                uploader_id=self.patient_a_uid,
                document_type="bill",
                original_filename="hosp_bill_1.pdf",
                stored_filename="hosp_bill_1.pdf",
                file_path=os.path.join(self.upload_dir, "hosp_bill_1.pdf"),
                sha256_hash="a" * 64,
                file_size_bytes=1500,
                mime_type="application/pdf",
            )
            bill_doc_2 = MedicalDocument(
                patient_id=self.patient_b_pid,
                uploader_id=self.patient_b_uid,
                document_type="bill",
                original_filename="hosp_bill_copy.pdf",
                stored_filename="hosp_bill_copy.pdf",
                file_path=os.path.join(self.upload_dir, "hosp_bill_copy.pdf"),
                sha256_hash="a" * 64,
                file_size_bytes=1500,
                mime_type="application/pdf",
            )
            db.session.add_all([bill_doc_1, bill_doc_2])
            db.session.commit()

            # DuplicateRecord linking bill_doc_2 -> bill_doc_1
            db.session.add(DuplicateRecord(
                document_id=bill_doc_2.document_id,
                matched_document_id=bill_doc_1.document_id,
                match_type="exact_sha256",
                similarity_percentage=100.0,
                is_cross_patient_duplicate=True,
                status="flagged",
            ))

            # Claims reusing bill_doc_1 directly AND using matched bill_doc_2 + duplicate policy/amount
            claim_1 = InsuranceClaim(
                claim_number="CLM-DUP-001",
                patient_id=self.patient_a_pid,
                policy_number="POL-STAR-9901",
                insurer_name="Star Health",
                claimed_amount=45000.0,
                bill_document_id=bill_doc_1.document_id,
                submitted_at=datetime(2026, 11, 10, 10, 0, 0),
            )
            claim_2 = InsuranceClaim(
                claim_number="CLM-DUP-002",
                patient_id=self.patient_a_pid,
                policy_number="POL-STAR-9901",
                insurer_name="Star Health",
                claimed_amount=45000.0,
                bill_document_id=bill_doc_1.document_id,
                submitted_at=datetime(2026, 11, 15, 10, 0, 0),
            )
            claim_3 = InsuranceClaim(
                claim_number="CLM-DUP-003",
                patient_id=self.patient_b_pid,
                policy_number="POL-HDFC-7788",
                insurer_name="HDFC Ergo",
                claimed_amount=45000.0,
                bill_document_id=bill_doc_2.document_id,
                submitted_at=datetime(2026, 11, 18, 10, 0, 0),
            )
            db.session.add_all([claim_1, claim_2, claim_3])
            db.session.commit()

            ins_doc_dups = detect_duplicate_insurance_documents()
            ins_claim_dups = detect_duplicate_insurance_claims()

            self.assertTrue(
                any(d["alert_type"] == "exact_insurance_document_reuse" and d["claim_a"] == "CLM-DUP-001" and d["claim_b"] == "CLM-DUP-002" for d in ins_doc_dups),
                f"Expected exact_insurance_document_reuse alert, got: {ins_doc_dups}"
            )
            self.assertTrue(
                any(d["alert_type"] == "matched_insurance_document_exact_sha256" and "CLM-DUP-003" in (d["claim_a"], d["claim_b"]) for d in ins_doc_dups),
                f"Expected matched_insurance_document_exact_sha256 alert, got: {ins_doc_dups}"
            )
            self.assertTrue(
                any(c["claim_a"] == "CLM-DUP-001" and c["claim_b"] == "CLM-DUP-002" for c in ins_claim_dups),
                f"Expected duplicate claim pair CLM-DUP-001 / CLM-DUP-002, got: {ins_claim_dups}"
            )

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.reviewer_id
            sess["role"] = "reviewer"
            sess["username"] = "reviewer_user"

        resp_api = self.client.get("/duplicates/api/insurance-duplicates")
        self.assertEqual(resp_api.status_code, 200)
        payload = resp_api.get_json()
        self.assertTrue(payload["success"])
        self.assertGreaterEqual(len(payload["duplicate_insurance_documents"]), 2)
        self.assertGreaterEqual(len(payload["duplicate_insurance_claims"]), 1)

        resp_page = self.client.get("/duplicates/")
        self.assertEqual(resp_page.status_code, 200)
        self.assertIn(b"Duplicate Insurance Documents", resp_page.data)
        self.assertIn(b"Duplicate Insurance Claims", resp_page.data)
        self.assertIn(b"CLM-DUP-001", resp_page.data)


if __name__ == "__main__":
    unittest.main()
