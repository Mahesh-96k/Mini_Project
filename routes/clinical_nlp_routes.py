from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session
from core.extensions import db
from models.document import MedicalDocument
from models.clinical_nlp import ClinicalNLPEntity
from models.user import User
from routes.auth_routes import login_required, role_required
from services.clinical_nlp_service import clinical_nlp_service

nlp_bp = Blueprint("nlp_bp", __name__, url_prefix="/nlp")


@nlp_bp.route("/inspect/<int:doc_id>")
@login_required
def inspect_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    # RBAC check: Patient can only view their own documents
    if current_user.role == "patient" and current_user.patient:
        if doc.patient_id != current_user.patient.patient_id:
            flash("Unauthorized access to document clinical NLP entities.", "danger")
            return redirect(url_for("document.list_documents"))

    entities = ClinicalNLPEntity.query.filter_by(document_id=doc_id).order_by(ClinicalNLPEntity.start_char.asc()).all()
    if not entities and doc.extracted_text_raw:
        res = clinical_nlp_service.extract_and_persist_entities(doc_id)
        entities = ClinicalNLPEntity.query.filter_by(document_id=doc_id).order_by(ClinicalNLPEntity.start_char.asc()).all()
        annotated_html = res.get("annotated_html", doc.extracted_text_raw or "")
    else:
        ent_dicts = [e.to_dict() for e in entities]
        for ed in ent_dicts:
            ed["category"] = ed["entity_category"]
            ed["text"] = ed["entity_text"]
        annotated_html = clinical_nlp_service.annotate_text_with_markup(doc.extracted_text_raw or "", ent_dicts)

    summary = clinical_nlp_service.get_document_entities_summary(doc_id)

    return render_template(
        "clinical_nlp/inspect.html",
        user=current_user,
        doc=doc,
        entities=entities,
        annotated_html=annotated_html,
        summary=summary,
    )


@nlp_bp.route("/extract/<int:doc_id>", methods=["POST"])
@login_required
@role_required("doctor", "admin", "verifier")
def trigger_extract(doc_id):
    doc = MedicalDocument.query.get_or_404(doc_id)
    res = clinical_nlp_service.extract_and_persist_entities(doc_id)

    if res.get("success"):
        flash(f"Clinical NLP extraction complete: isolated {res['total_entities']} medical entities.", "success")
    else:
        flash(f"Extraction failed: {res.get('error')}", "danger")

    return redirect(url_for("nlp_bp.inspect_document", doc_id=doc_id))


@nlp_bp.route("/api/entities/<int:doc_id>")
@login_required
def api_entities(doc_id):
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        return jsonify({"success": False, "error": "Document not found"}), 404

    summary = clinical_nlp_service.get_document_entities_summary(doc_id)
    return jsonify({"success": True, "document_id": doc_id, "data": summary})


@nlp_bp.route("/api/extract", methods=["POST"])
@login_required
def api_extract():
    data = request.get_json(silent=True) or {}
    text = data.get("text", "")
    if not text:
        return jsonify({"success": False, "error": "'text' field required"}), 400

    entities = clinical_nlp_service.extract_clinical_entities(text)
    annotated = clinical_nlp_service.annotate_text_with_markup(text, entities)
    return jsonify({
        "success": True,
        "total_entities": len(entities),
        "entities": entities,
        "annotated_html": annotated,
    })
