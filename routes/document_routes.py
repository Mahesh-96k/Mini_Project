import os
import io
from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    send_file,
    jsonify,
    current_app,
)

from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, FieldCorrectionHistory, DuplicateRecord
from routes.auth_routes import login_required
from services.document_service import (
    save_and_ingest_document,
    process_medical_document,
    correct_extracted_field,
    get_or_create_patient_for_user,
    read_document_bytes,
)

doc_bp = Blueprint("document", __name__, url_prefix="/documents")


def check_document_access(doc: MedicalDocument, user_id: int, user_role: str) -> bool:
    """
    Enforces document privacy and ownership:
    - Admin, Reviewer, and Hospital/Lab staff can view all records.
    - Patients can view only documents belonging to their own patient profile or uploaded by them.
    """
    if user_role in ("admin", "reviewer", "hospital_staff", "lab_staff"):
        return True

    if doc.uploader_id == user_id:
        return True

    patient = Patient.query.filter_by(user_id=user_id).first()
    if patient and doc.patient_id == patient.patient_id:
        return True

    return False


@doc_bp.route("/upload", methods=["GET", "POST"])
@login_required
def upload_document():
    current_user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    if request.method == "POST":
        file = request.files.get("document_file")
        document_type = request.form.get("document_type", "auto").strip().lower() or "auto"
        selected_patient_id = request.form.get("patient_id")
        custom_patient_name = request.form.get("custom_patient_name", "").strip() or None

        if not file or not file.filename:
            flash("Please select a file to upload.")
            return redirect(request.url)

        upload_folder = current_app.config.get("UPLOAD_FOLDER") or os.path.join(current_app.root_path, "private_uploads")

        # Parse patient assignment
        patient_id = None
        if role in ("admin", "reviewer", "hospital_staff", "lab_staff") and selected_patient_id:
            try:
                patient_id = int(selected_patient_id)
            except ValueError:
                patient_id = None

        try:
            # Save and ingest
            doc = save_and_ingest_document(
                uploader=current_user,
                file_storage=file,
                upload_folder=upload_folder,
                document_type=document_type,
                patient_id=patient_id,
                custom_patient_name=custom_patient_name,
            )

            # Process OCR extraction immediately
            process_medical_document(doc.document_id)

            flash(f"'{doc.original_filename}' successfully uploaded and processed via {doc.ocr_method}!")
            return redirect(url_for("document.view_extraction", doc_id=doc.document_id))

        except ValueError as ve:
            flash(f"Upload Validation Error: {str(ve)}")
            return redirect(request.url)
        except Exception as exc:
            current_app.logger.exception("Upload or OCR processing error")
            flash(f"Document processing failed: {str(exc)}")
            return redirect(request.url)

    # GET request
    patients_list = []
    if role in ("admin", "reviewer", "hospital_staff", "lab_staff"):
        patients_list = Patient.query.order_by(Patient.full_name.asc()).all()

    return render_template("document/upload.html", patients=patients_list, user=session)


@doc_bp.route("")
@login_required
def list_documents():
    user_id = session["user_id"]
    role = session.get("role", "patient")

    if role in ("admin", "reviewer", "hospital_staff", "lab_staff"):
        documents = MedicalDocument.query.order_by(MedicalDocument.upload_timestamp.desc()).all()
    else:
        patient = Patient.query.filter_by(user_id=user_id).first()
        patient_id = patient.patient_id if patient else -1
        documents = (
            MedicalDocument.query.filter(
                (MedicalDocument.uploader_id == user_id) | (MedicalDocument.patient_id == patient_id)
            )
            .order_by(MedicalDocument.upload_timestamp.desc())
            .all()
        )

    # Find documents with duplicate records
    dup_rows = DuplicateRecord.query.with_entities(DuplicateRecord.document_id, DuplicateRecord.matched_document_id).all()
    duplicate_doc_ids = set()
    for d1, d2 in dup_rows:
        duplicate_doc_ids.add(d1)
        duplicate_doc_ids.add(d2)

    return render_template("document/list.html", documents=documents, user=session, duplicate_doc_ids=duplicate_doc_ids)


@doc_bp.route("/<int:doc_id>/preview")
@login_required
def preview_document(doc_id: int):
    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, session["user_id"], session.get("role", "patient")):
        flash("Access Denied: You do not have permission to view this medical record.")
        return redirect(url_for("document.list_documents")), 403

    if not os.path.exists(doc.file_path):
        flash("Document file not found on server storage.")
        return redirect(url_for("document.list_documents")), 404

    decrypted_bytes = read_document_bytes(doc)
    return send_file(io.BytesIO(decrypted_bytes), mimetype=doc.mime_type, download_name=doc.original_filename)


@doc_bp.route("/<int:doc_id>/encrypt", methods=["POST"])
@login_required
def encrypt_document_storage(doc_id: int):
    """Encrypts the stored medical document file at rest and refreshes encrypted PHI vault."""
    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, session["user_id"], session.get("role", "patient")):
        return jsonify({"success": False, "error": "Access denied"}), 403

    from services.security_service import encrypt_document_vault
    res = encrypt_document_vault(doc_id, encrypt_file_on_disk=True)
    if request.is_json or request.path.startswith("/documents/api"):
        return jsonify(res), 200 if res.get("success") else 400
    flash("Document and medical data encrypted at rest using Fernet AES-128-HMAC-SHA256.", "success")
    return redirect(url_for("document.view_extraction", doc_id=doc_id))


@doc_bp.route("/api/<int:doc_id>/vault", methods=["GET"])
@login_required
def api_document_vault(doc_id: int):
    """Decrypts and verifies integrity of the stored encrypted PHI vault for authorized callers."""
    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, session["user_id"], session.get("role", "patient")):
        return jsonify({"success": False, "error": "Access denied"}), 403

    from services.security_service import decrypt_document_vault, encrypt_document_vault
    res = decrypt_document_vault(doc_id)
    if not res.get("success"):
        encrypt_document_vault(doc_id, encrypt_file_on_disk=False)
        res = decrypt_document_vault(doc_id)
    return jsonify(res), 200 if res.get("success") else 404


def _build_document_summary_payload(doc: MedicalDocument, fields: list) -> dict:
    """Builds a structured clinical dictionary from a MedicalDocument and its active ExtractedFields."""
    f_map = {f.field_name: f.display_value for f in fields if f.display_value and f.display_value != "N/A"}
    tests = []
    seen_tests = set()
    for f in fields:
        if f.field_category in ("all_tests", "lab_test") and (f.extracted_value or f.corrected_value):
            t_name = (f.field_label or f.field_name).strip()
            if t_name.lower() in seen_tests:
                continue
            seen_tests.add(t_name.lower())
            tests.append({
                "test_name": t_name,
                "value": f.display_value,
                "unit": f.unit or "",
                "reference_range": f.reference_range or "",
            })
    return {
        "patient_name": f_map.get("patient_name", ""),
        "patient_id": f_map.get("patient_id", ""),
        "doctor_name": f_map.get("doctor_name", ""),
        "hospital_name": f_map.get("hospital_name", ""),
        "lab_name": f_map.get("lab_name", ""),
        "report_date": f_map.get("report_date", ""),
        "report_number": f_map.get("report_no", ""),
        "diagnosis": f_map.get("diagnosis", ""),
        "tests": tests,
        "raw_text": (doc.extracted_text_raw or "")[:4000],
    }


def _collect_intelligence_context(doc: MedicalDocument, fields: list) -> dict:
    """Safely collects classification, terminology (LOINC/ICD-10/RxNorm), multilingual, and summary context."""
    # 1. Classification
    classification_info = {"predicted_type": doc.document_type, "confidence_score": 0.0, "features_matched": []}
    try:
        from models.document_classifier import DocumentClassificationRecord
        from services.document_classifier_service import document_classifier_service
        rec = DocumentClassificationRecord.query.filter_by(document_id=doc.document_id).first()
        if not rec and doc.extracted_text_raw:
            document_classifier_service.classify_and_tag_document(doc.document_id)
            rec = DocumentClassificationRecord.query.filter_by(document_id=doc.document_id).first()
        if rec:
            classification_info = rec.to_dict()
        elif doc.extracted_text_raw:
            classification_info = document_classifier_service.classify_text(doc.extracted_text_raw)
    except Exception:
        try:
            from services.document_classifier_service import document_classifier_service
            classification_info = document_classifier_service.classify_text(doc.extracted_text_raw or doc.original_filename or "")
        except Exception:
            pass

    # 2. Terminology Tags (LOINC / ICD-10 / RxNorm)
    terminology_tags = []
    try:
        from services.terminology_service import get_document_standard_codes, tag_document_concepts
        terminology_tags = get_document_standard_codes(doc.document_id)
        if not terminology_tags and (doc.extracted_text_raw or fields):
            tag_res = tag_document_concepts(doc.document_id)
            terminology_tags = tag_res.get("tags", [])
    except Exception:
        terminology_tags = []

    # 3. Multilingual Script & Concept Extraction
    multilingual_info = {
        "primary_language": "eng",
        "detected_languages": ["English"],
        "script_distribution": {"latin": 100.0},
        "extracted_concepts": [],
        "translated_text": "",
    }
    try:
        from models.multilingual_ocr import MultilingualOCRRecord
        from services.multilingual_ocr_service import multilingual_ocr_service
        ml_rec = MultilingualOCRRecord.query.filter_by(document_id=doc.document_id).first()
        if not ml_rec and doc.extracted_text_raw:
            multilingual_ocr_service.process_document_multilingual(doc.document_id)
            ml_rec = MultilingualOCRRecord.query.filter_by(document_id=doc.document_id).first()
        if ml_rec:
            multilingual_info = {
                "primary_language": ml_rec.primary_language,
                "detected_languages": ml_rec.detected_languages,
                "script_distribution": ml_rec.get_script_distribution(),
                "extracted_concepts": ml_rec.get_extracted_concepts(),
                "translated_text": ml_rec.translated_english_text or "",
            }
        elif doc.extracted_text_raw:
            s_info = multilingual_ocr_service.detect_scripts(doc.extracted_text_raw)
            t_info = multilingual_ocr_service.translate_and_normalize(doc.extracted_text_raw)
            multilingual_info.update(s_info)
            multilingual_info["extracted_concepts"] = t_info.get("extracted_concepts", [])
            multilingual_info["translated_text"] = t_info.get("translated_text", "")
    except Exception:
        try:
            from services.multilingual_ocr_service import multilingual_ocr_service
            s_info = multilingual_ocr_service.detect_scripts(doc.extracted_text_raw or "")
            t_info = multilingual_ocr_service.translate_and_normalize(doc.extracted_text_raw or "")
            multilingual_info.update(s_info)
            multilingual_info["extracted_concepts"] = t_info.get("extracted_concepts", [])
        except Exception:
            pass

    # 4. Deterministic Baseline Summary
    initial_summary = ""
    try:
        from document_analyzer import _rule_based_medical_summary_fallback
        initial_summary = _rule_based_medical_summary_fallback(_build_document_summary_payload(doc, fields))
    except Exception:
        initial_summary = ""

    return {
        "classification_info": classification_info,
        "terminology_tags": terminology_tags,
        "multilingual_info": multilingual_info,
        "initial_summary": initial_summary,
        "classifier_url": url_for("classifier_bp.inspect_document", doc_id=doc.document_id) if "classifier_bp" in current_app.blueprints else None,
        "terminology_url": url_for("terminology.view_document_tags", doc_id=doc.document_id) if "terminology" in current_app.blueprints else None,
        "multilingual_url": url_for("multilingual.inspect_document", doc_id=doc.document_id) if "multilingual" in current_app.blueprints else None,
        "verification_url": url_for("verification.verification_report_view", doc_id=doc.document_id) if "verification" in current_app.blueprints else None,
        "test_analysis_url": url_for("test_analysis.view_blood_test_analysis", doc_id=doc.document_id) if "test_analysis" in current_app.blueprints else None,
    }


@doc_bp.route("/<int:doc_id>/extraction")
@login_required
def view_extraction(doc_id: int):
    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, session["user_id"], session.get("role", "patient")):
        flash("Access Denied: Unauthorized access to clinical document data.")
        return redirect(url_for("document.list_documents")), 403

    fields = ExtractedField.query.filter_by(document_id=doc.document_id).order_by(ExtractedField.field_id.asc()).all()

    # Partition fields for organized presentation
    demographics = [f for f in fields if f.field_category in ("patient", "doctor", "hospital", "date", "report_info")]
    lab_tests = [f for f in fields if f.field_category == "lab_test"]
    diagnostics = [f for f in fields if f.field_category in ("diagnosis", "prescription")]
    all_tests = [f for f in fields if f.field_category == "all_tests"]

    # Calculate detected count
    detected_count = sum(1 for f in demographics + lab_tests if f.extracted_value or f.corrected_value)
    total_key_count = len(demographics) + len(lab_tests)
    needs_review = (doc.average_confidence < 0.60 or detected_count < 3)

    # Find duplicate records involving this document
    duplicates = DuplicateRecord.query.filter(
        (DuplicateRecord.document_id == doc.document_id) |
        (DuplicateRecord.matched_document_id == doc.document_id)
    ).all()

    intel = _collect_intelligence_context(doc, fields)

    return render_template(
        "document/extraction_results.html",
        document=doc,
        demographics=demographics,
        lab_tests=lab_tests,
        diagnostics=diagnostics,
        all_tests=all_tests,
        all_fields=fields,
        duplicates=duplicates,
        detected_count=detected_count,
        total_key_count=total_key_count,
        needs_review=needs_review,
        user=session,
        **intel,
    )


@doc_bp.route("/<int:doc_id>/summarize", methods=["POST"])
@login_required
def summarize_document_endpoint(doc_id: int):
    """Generates a patient-friendly clinical executive summary for a processed MedicalDocument."""
    doc = MedicalDocument.query.get_or_404(doc_id)
    if not check_document_access(doc, session["user_id"], session.get("role", "patient")):
        return jsonify({"success": False, "error": "Access denied"}), 403

    fields = ExtractedField.query.filter_by(document_id=doc.document_id).order_by(ExtractedField.field_id.asc()).all()
    payload = _build_document_summary_payload(doc, fields)

    from document_analyzer import summarize_medical_report
    summary_text = summarize_medical_report(payload)
    return jsonify({"success": True, "summary": summary_text})


@doc_bp.route("/<int:doc_id>/correct", methods=["GET", "POST"])
@login_required
def correct_fields(doc_id: int):
    doc = MedicalDocument.query.get_or_404(doc_id)
    current_user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    if not check_document_access(doc, current_user.user_id, role):
        flash("Access Denied: You cannot modify this document's extracted fields.")
        return redirect(url_for("document.list_documents")), 403

    if request.method == "POST":
        fields = ExtractedField.query.filter_by(document_id=doc.document_id).all()
        reason = request.form.get("correction_reason", "Manual verification update").strip()
        updated_count = 0

        for f in fields:
            form_key = f"field_{f.field_id}"
            if form_key in request.form:
                new_val = request.form[form_key].strip()
                current_display = f.display_value
                if new_val != (current_display if current_display != "N/A" else ""):
                    correct_extracted_field(f.field_id, new_val, current_user, reason=reason)
                    updated_count += 1

        flash(f"Successfully updated {updated_count} field(s) with audit history recorded.")
        return redirect(url_for("document.view_extraction", doc_id=doc.document_id))

    # GET request
    fields = ExtractedField.query.filter_by(document_id=doc.document_id).order_by(ExtractedField.field_id.asc()).all()
    corrections_history = (
        FieldCorrectionHistory.query.join(ExtractedField)
        .filter(ExtractedField.document_id == doc.document_id)
        .order_by(FieldCorrectionHistory.changed_at.desc())
        .all()
    )

    return render_template(
        "document/correct_fields.html",
        document=doc,
        fields=fields,
        corrections=corrections_history,
        user=session,
    )


@doc_bp.route("/<int:doc_id>/report/pdf", methods=["GET"])
@login_required
def download_document_report_pdf(doc_id):
    return redirect(url_for("risk.download_risk_pdf", doc_id=doc_id))

