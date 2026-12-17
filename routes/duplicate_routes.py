import logging
from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    jsonify,
    current_app,
)

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, DuplicateRecord, ExtractedField
from routes.auth_routes import login_required, role_required
from services.duplicate_detector import (
    run_multi_modal_duplicate_scan,
    recalculate_all_duplicates,
    detect_duplicate_insurance_documents,
    detect_duplicate_insurance_claims,
)

logger = logging.getLogger("meditrust.duplicate")

dup_bp = Blueprint("duplicate", __name__, url_prefix="/duplicates")


def user_can_access_duplicate(dup: DuplicateRecord, user: User, role: str) -> bool:
    """
    RBAC Access Check for Duplicate Record:
    - Admins, Reviewers, Hospital/Lab staff can inspect all duplicates.
    - Patients can only inspect duplicates involving documents belonging to them.
    """
    if role in ("admin", "reviewer", "hospital_staff", "lab_staff"):
        return True

    # Check if patient owns either document
    patient = Patient.query.filter_by(user_id=user.user_id).first()
    patient_id = patient.patient_id if patient else None

    doc = dup.document
    matched = dup.matched_document

    if (
        (doc and (doc.uploader_id == user.user_id or doc.patient_id == patient_id))
        or (matched and (matched.uploader_id == user.user_id or matched.patient_id == patient_id))
    ):
        return True

    return False


@dup_bp.route("/", methods=["GET"])
@login_required
def list_duplicates():
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    status_filter = request.args.get("status", "all").strip().lower()
    cross_patient_filter = request.args.get("cross_patient", "all").strip()
    match_type_filter = request.args.get("match_type", "all").strip().lower()
    patient_filter = request.args.get("patient_id", type=int)
    search_q = request.args.get("q", "").strip()

    query = DuplicateRecord.query.join(
        MedicalDocument, DuplicateRecord.document_id == MedicalDocument.document_id
    )

    scoped_patient_id = None
    # Patient isolation
    if role == "patient":
        patient = Patient.query.filter_by(user_id=user.user_id).first()
        patient_id = patient.patient_id if patient else -1
        scoped_patient_id = patient_id
        query = query.filter(
            (MedicalDocument.uploader_id == user.user_id)
            | (MedicalDocument.patient_id == patient_id)
        )
    elif patient_filter:
        scoped_patient_id = patient_filter
        query = query.filter(MedicalDocument.patient_id == patient_filter)

    # Filter by Status
    if status_filter in ("flagged", "reviewed", "dismissed"):
        query = query.filter(DuplicateRecord.status == status_filter)

    # Filter by Cross-Patient
    if cross_patient_filter == "1":
        query = query.filter(DuplicateRecord.is_cross_patient_duplicate.is_(True))
    elif cross_patient_filter == "0":
        query = query.filter(DuplicateRecord.is_cross_patient_duplicate.is_(False))

    # Filter by Match Type
    valid_match_types = (
        "exact_sha256",
        "perceptual_image_hash",
        "text_cosine_similarity",
        "duplicate_report_number",
        "patient_duplicate",
        "near_duplicate_similarity",
    )
    if match_type_filter in valid_match_types:
        query = query.filter(DuplicateRecord.match_type == match_type_filter)

    # Search filter (filename or evidence)
    if search_q:
        query = query.filter(
            (MedicalDocument.original_filename.ilike(f"%{search_q}%"))
            | (DuplicateRecord.evidence_text.ilike(f"%{search_q}%"))
        )

    records = query.order_by(DuplicateRecord.detected_at.desc()).all()

    # Calculate summary metrics
    total_count = len(records)
    flagged_count = sum(1 for r in records if r.status == "flagged")
    cross_patient_count = sum(1 for r in records if r.is_cross_patient_duplicate)
    insurance_doc_duplicates = detect_duplicate_insurance_documents(patient_id=scoped_patient_id)
    duplicate_claims = detect_duplicate_insurance_claims(patient_id=scoped_patient_id)

    return render_template(
        "duplicate/list.html",
        records=records,
        user=user,
        role=role,
        status_filter=status_filter,
        cross_patient_filter=cross_patient_filter,
        match_type_filter=match_type_filter,
        search_q=search_q,
        total_count=total_count,
        flagged_count=flagged_count,
        cross_patient_count=cross_patient_count,
        insurance_doc_duplicates=insurance_doc_duplicates,
        duplicate_claims=duplicate_claims,
    )


@dup_bp.route("/<int:dup_id>", methods=["GET"])
@login_required
def view_duplicate(dup_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    dup = DuplicateRecord.query.get_or_404(dup_id)

    if not user_can_access_duplicate(dup, user, role):
        flash("Access Denied: You do not have permission to view this duplicate audit record.")
        return redirect(url_for("duplicate.list_duplicates"))

    doc1 = dup.document
    doc2 = dup.matched_document

    # Fetch extracted fields for side-by-side comparison
    fields1 = ExtractedField.query.filter_by(document_id=doc1.document_id).order_by(ExtractedField.field_category).all()
    fields2 = ExtractedField.query.filter_by(document_id=doc2.document_id).order_by(ExtractedField.field_category).all()

    # Build aligned field dictionary for side-by-side display
    field_map1 = {f.field_name: f for f in fields1}
    field_map2 = {f.field_name: f for f in fields2}
    all_field_names = sorted(set(list(field_map1.keys()) + list(field_map2.keys())))

    aligned_fields = []
    for fn in all_field_names:
        f1 = field_map1.get(fn)
        f2 = field_map2.get(fn)
        label = (f1.field_label if f1 else None) or (f2.field_label if f2 else fn)
        category = (f1.field_category if f1 else None) or (f2.field_category if f2 else "general")
        val1 = f1.display_value if f1 else "—"
        val2 = f2.display_value if f2 else "—"
        is_identical = (f1 is not None and f2 is not None and val1.strip().lower() == val2.strip().lower())

        aligned_fields.append({
            "name": fn,
            "label": label,
            "category": category,
            "doc1_field": f1,
            "doc2_field": f2,
            "doc1_val": val1,
            "doc2_val": val2,
            "is_identical": is_identical,
        })

    return render_template(
        "duplicate/detail.html",
        dup=dup,
        doc1=doc1,
        doc2=doc2,
        aligned_fields=aligned_fields,
        user=user,
        role=role,
    )


@dup_bp.route("/<int:dup_id>/status", methods=["POST"])
@login_required
@role_required("admin", "reviewer")
def update_status(dup_id: int):
    user = User.query.get(session["user_id"])
    dup = DuplicateRecord.query.get_or_404(dup_id)

    new_status = request.form.get("status", "flagged").strip().lower()
    notes = request.form.get("notes", "").strip()

    if new_status not in ("flagged", "reviewed", "dismissed"):
        flash("Invalid status selection.")
        return redirect(url_for("duplicate.view_duplicate", dup_id=dup_id))

    old_status = dup.status
    dup.status = new_status
    db.session.commit()

    # Audit Trail Log
    audit = AuditTrailLog(
        user_id=user.user_id,
        action_type="DUPLICATE_STATUS_UPDATE",
        details=f"Duplicate #{dup.dup_id} status changed from '{old_status}' to '{new_status}'. Reviewer note: '{notes or 'None'}'",
    )
    db.session.add(audit)
    db.session.commit()

    flash(f"Duplicate match #{dup.dup_id} updated to status '{new_status}'.")
    return redirect(url_for("duplicate.view_duplicate", dup_id=dup_id))


@dup_bp.route("/scan/<int:doc_id>", methods=["POST"])
@login_required
def trigger_scan(doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)

    # Permission check
    if role == "patient" and doc.uploader_id != user.user_id:
        patient = Patient.query.filter_by(user_id=user.user_id).first()
        if not patient or doc.patient_id != patient.patient_id:
            flash("Access denied.")
            return redirect(url_for("document.list_documents"))

    try:
        new_records = run_multi_modal_duplicate_scan(doc_id)
        flash(f"Duplicate scan completed for Document #{doc_id}. {len(new_records)} potential match(es) identified.")
    except Exception as exc:
        current_app.logger.exception(f"Error scanning document #{doc_id}: {exc}")
        flash(f"Duplicate scan failed: {str(exc)}")

    return redirect(url_for("document.view_extraction", doc_id=doc_id))


@dup_bp.route("/api/doc/<int:doc_id>", methods=["GET"])
@login_required
def get_document_duplicates_api(doc_id: int):
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)

    if role == "patient" and doc.uploader_id != user.user_id:
        patient = Patient.query.filter_by(user_id=user.user_id).first()
        if not patient or doc.patient_id != patient.patient_id:
            return jsonify({"error": "Unauthorized"}), 403

    records = DuplicateRecord.query.filter_by(document_id=doc_id).all()
    return jsonify({
        "document_id": doc_id,
        "duplicate_count": len(records),
        "duplicates": [r.to_dict() for r in records],
    })


@dup_bp.route("/api/insurance-duplicates", methods=["GET"])
@login_required
def get_insurance_duplicates_api():
    """Returns duplicate insurance documents and duplicate insurance claims."""
    user = User.query.get(session["user_id"])
    role = session.get("role", "patient")
    scoped_pid = None
    if role == "patient":
        pat = Patient.query.filter_by(user_id=user.user_id).first()
        scoped_pid = pat.patient_id if pat else -1

    doc_dups = detect_duplicate_insurance_documents(patient_id=scoped_pid)
    claim_dups = detect_duplicate_insurance_claims(patient_id=scoped_pid)
    return jsonify({
        "success": True,
        "duplicate_insurance_documents": doc_dups,
        "duplicate_insurance_claims": claim_dups,
    })
