from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session
from core.extensions import db
from models.document import MedicalDocument
from models.patient import Patient
from models.user import User
from models.multilingual_ocr import MultilingualOCRRecord
from routes.auth_routes import login_required
from services.multilingual_ocr_service import multilingual_ocr_service

multilingual_bp = Blueprint("multilingual", __name__, url_prefix="/multilingual")


@multilingual_bp.route("/inspect/<int:doc_id>", methods=["GET"])
@login_required
def inspect_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    # RBAC check: Patient can only inspect their own document
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            flash("Unauthorized access to document multilingual details.", "danger")
            return redirect(url_for("patient.patient_dashboard"))

    record = MultilingualOCRRecord.query.filter_by(document_id=doc_id).first()
    if not record:
        multilingual_ocr_service.process_document_multilingual(doc_id)
        record = MultilingualOCRRecord.query.filter_by(document_id=doc_id).first()

    return render_template(
        "multilingual/inspect.html",
        user=current_user,
        doc=doc,
        record=record,
        distribution=record.get_script_distribution() if record else {},
        concepts=record.get_extracted_concepts() if record else [],
    )


@multilingual_bp.route("/process/<int:doc_id>", methods=["POST"])
@login_required
def process_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

    res = multilingual_ocr_service.process_document_multilingual(doc_id)
    if request.is_json:
        return jsonify(res)

    flash("Multilingual OCR processing completed.", "info")
    return redirect(url_for("multilingual.inspect_document", doc_id=doc_id))


@multilingual_bp.route("/api/translate-text", methods=["POST"])
@login_required
def api_translate_text():
    data = request.get_json(silent=True) or request.form
    text = data.get("text", "")
    if not text:
        return jsonify({"success": False, "error": "No text provided"}), 400

    script_info = multilingual_ocr_service.detect_scripts(text)
    trans_info = multilingual_ocr_service.translate_and_normalize(text)
    biomarkers = multilingual_ocr_service.extract_multilingual_biomarkers(text)

    return jsonify({
        "success": True,
        "script_info": script_info,
        "translated_text": trans_info["translated_text"],
        "extracted_concepts": trans_info["extracted_concepts"],
        "biomarkers": biomarkers,
    })
