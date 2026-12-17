"""
Routes for Medical Terminology & Coding Normalization
(LOINC, ICD-10, RxNorm, SNOMED-CT)
"""

from flask import Blueprint, render_template, request, jsonify, flash, redirect, url_for, session, abort
from core.extensions import db
from models.user import User
from models.patient import Patient
from models.document import MedicalDocument
from models.terminology import MedicalConceptMapping, DocumentCodeTag
from services.terminology_service import (
    normalize_term,
    tag_document_concepts,
    get_document_standard_codes,
    search_concepts,
    seed_default_terminologies,
)
from routes.auth_routes import login_required, role_required

terminology_bp = Blueprint("terminology", __name__, url_prefix="/terminology")


@terminology_bp.route("/", methods=["GET"])
@login_required
def browser():
    """Terminology browser showcasing LOINC, ICD-10, and RxNorm knowledge base."""
    seed_default_terminologies()

    system_filter = request.args.get("system", "").strip()
    category_filter = request.args.get("category", "").strip()
    query_text = request.args.get("q", "").strip()

    concepts = search_concepts(
        query_text=query_text,
        standard_system=system_filter if system_filter else None,
        category=category_filter if category_filter else None,
        limit=100
    )

    # Statistics
    total_mappings = MedicalConceptMapping.query.count()
    total_loinc = MedicalConceptMapping.query.filter_by(standard_system="LOINC").count()
    total_icd10 = MedicalConceptMapping.query.filter_by(standard_system="ICD-10").count()
    total_rxnorm = MedicalConceptMapping.query.filter_by(standard_system="RxNorm").count()

    return render_template(
        "terminology/browser.html",
        concepts=concepts,
        query_text=query_text,
        system_filter=system_filter,
        category_filter=category_filter,
        stats={
            "total": total_mappings,
            "loinc": total_loinc,
            "icd10": total_icd10,
            "rxnorm": total_rxnorm,
        }
    )


@terminology_bp.route("/document/<int:doc_id>", methods=["GET"])
@login_required
def view_document_tags(doc_id):
    """View standardized ontology codes mapped to a specific medical document."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        flash("Medical document not found.", "danger")
        return redirect(url_for("document.list_documents"))

    # RBAC Ownership check
    current_user = User.query.get(session.get("user_id"))
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            abort(403)

    # Ensure document is tagged
    tags = get_document_standard_codes(doc_id)
    if not tags:
        # Auto-tag on first view
        tag_result = tag_document_concepts(doc_id)
        tags = tag_result.get("tags", [])

    return render_template(
        "terminology/document_tags.html",
        document=doc,
        tags=tags,
    )


@terminology_bp.route("/tag/<int:doc_id>", methods=["POST"])
@login_required
@role_required("admin", "doctor", "hospital", "forensic_auditor")
def tag_document(doc_id):
    """Triggers terminology extraction and normalization for a document."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        flash("Medical document not found.", "danger")
        return redirect(url_for("document.list_documents"))

    result = tag_document_concepts(doc_id)
    flash(
        f"Terminology Tagging Completed: {result.get('tagged_count', 0)} concepts identified "
        f"({result.get('loinc_count', 0)} LOINC, {result.get('icd10_count', 0)} ICD-10, {result.get('rxnorm_count', 0)} RxNorm).",
        "success"
    )
    return redirect(url_for("terminology.view_document_tags", doc_id=doc_id))


# ---------------------------------------------------------
# REST APIs for Normalization & Search
# ---------------------------------------------------------

@terminology_bp.route("/api/normalize", methods=["GET"])
@login_required
def api_normalize():
    """API endpoint to normalize an arbitrary clinical term."""
    term = request.args.get("term", "").strip()
    system = request.args.get("system", "").strip() or None

    if not term:
        return jsonify({"error": "Query parameter 'term' is required"}), 400

    result = normalize_term(term, standard_system=system)
    return jsonify(result)


@terminology_bp.route("/api/search", methods=["GET"])
@login_required
def api_search():
    """API endpoint to search the medical concept knowledge base."""
    query = request.args.get("q", "").strip()
    system = request.args.get("system", "").strip() or None
    category = request.args.get("category", "").strip() or None
    limit = int(request.args.get("limit", 50))

    results = search_concepts(query, standard_system=system, category=category, limit=limit)
    return jsonify({"count": len(results), "results": results})


@terminology_bp.route("/api/document/<int:doc_id>", methods=["GET"])
@login_required
def api_document_tags(doc_id):
    """API endpoint returning standardized tags for a document."""
    doc = MedicalDocument.query.get(doc_id)
    if not doc:
        return jsonify({"error": "Document not found"}), 404

    current_user = User.query.get(session.get("user_id"))
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            return jsonify({"error": "Unauthorized"}), 403

    tags = get_document_standard_codes(doc_id)
    return jsonify({"document_id": doc_id, "tag_count": len(tags), "tags": tags})
