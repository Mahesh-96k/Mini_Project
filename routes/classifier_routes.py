from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session
from core.extensions import db
from models.document import MedicalDocument
from models.document_classifier import DocumentClassificationRecord
from models.user import User
from routes.auth_routes import login_required, role_required
from services.document_classifier_service import document_classifier_service

classifier_bp = Blueprint("classifier_bp", __name__, url_prefix="/classifier")


@classifier_bp.route("/")
@login_required
def index():
    return redirect(url_for("classifier_bp.dashboard"))


@classifier_bp.route("/dashboard")
@login_required
def dashboard():
    current_user = User.query.get(session.get("user_id"))
    stats = document_classifier_service.get_classification_stats()

    # Query recent documents
    query = MedicalDocument.query
    if current_user.role == "patient" and current_user.patient:
        query = query.filter_by(patient_id=current_user.patient.patient_id)

    documents = query.order_by(MedicalDocument.upload_timestamp.desc()).limit(50).all()

    return render_template(
        "classifier/dashboard.html",
        user=current_user,
        stats=stats,
        documents=documents,
    )


@classifier_bp.route("/inspect/<int:doc_id>")
@login_required
def inspect_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    # RBAC check: Patient can only view their own documents
    if current_user.role == "patient" and current_user.patient:
        if doc.patient_id != current_user.patient.patient_id:
            flash("Unauthorized access to document classification.", "danger")
            return redirect(url_for("classifier_bp.dashboard"))

    record = DocumentClassificationRecord.query.filter_by(document_id=doc_id).first()
    if not record:
        # Run auto-classification on demand
        document_classifier_service.classify_and_tag_document(doc_id)
        record = DocumentClassificationRecord.query.filter_by(document_id=doc_id).first()

    return render_template(
        "classifier/inspect.html",
        user=current_user,
        doc=doc,
        record=record,
        all_types=["lab_report", "prescription", "medical_bill", "discharge_summary", "radiology_report"],
    )


@classifier_bp.route("/classify/<int:doc_id>", methods=["POST"])
@login_required
def trigger_classify(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    if current_user.role == "patient" and current_user.patient:
        if doc.patient_id != current_user.patient.patient_id:
            flash("Unauthorized action.", "danger")
            return redirect(url_for("classifier_bp.dashboard"))

    res = document_classifier_service.classify_and_tag_document(doc_id)
    if res.get("success"):
        flash(f"Document classified as '{res['classification']['predicted_type']}' with {res['classification']['confidence_score']:.1%} confidence.", "success")
    else:
        flash(f"Classification failed: {res.get('error')}", "danger")

    return redirect(url_for("classifier_bp.inspect_document", doc_id=doc_id))


@classifier_bp.route("/override/<int:doc_id>", methods=["POST"])
@login_required
@role_required("doctor", "admin", "verifier")
def override_classification(doc_id):
    current_user = User.query.get(session.get("user_id"))
    confirmed_type = request.form.get("confirmed_type")

    valid_types = ["lab_report", "prescription", "medical_bill", "discharge_summary", "radiology_report"]
    if not confirmed_type or confirmed_type not in valid_types:
        flash("Invalid document classification type selected.", "danger")
        return redirect(url_for("classifier_bp.inspect_document", doc_id=doc_id))

    res = document_classifier_service.override_classification(
        document_id=doc_id,
        confirmed_type=confirmed_type,
        reviewer_id=current_user.user_id,
    )

    if res.get("success"):
        flash(f"Document classification confirmed as '{confirmed_type}'.", "success")
    else:
        flash(f"Override failed: {res.get('error')}", "danger")

    return redirect(url_for("classifier_bp.inspect_document", doc_id=doc_id))


@classifier_bp.route("/api/classify", methods=["GET", "POST"])
@login_required
def api_classify():
    """
    JSON API for text or document classification.
    """
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        doc_id = data.get("document_id")
        text = data.get("text")
    else:
        doc_id = request.args.get("doc_id", type=int)
        text = request.args.get("text")

    if doc_id:
        doc = MedicalDocument.query.get(doc_id)
        if not doc:
            return jsonify({"success": False, "error": "Document not found"}), 404
        res = document_classifier_service.classify_and_tag_document(doc_id)
        return jsonify(res)

    if text:
        res = document_classifier_service.classify_text(text)
        return jsonify({"success": True, "classification": res})

    return jsonify({"success": False, "error": "Either 'document_id' or 'text' must be provided."}), 400


@classifier_bp.route("/api/stats")
@login_required
def api_stats():
    stats = document_classifier_service.get_classification_stats()
    return jsonify({"success": True, "stats": stats})
