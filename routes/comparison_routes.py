from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, abort

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ReportComparisonRecord
from routes.auth_routes import login_required
from routes.document_routes import check_document_access
from services.comparison_service import compare_medical_reports, record_comparison_history
from services.document_service import get_or_create_patient_for_user

compare_bp = Blueprint("comparison", __name__, url_prefix="/compare")


@compare_bp.route("", methods=["GET"])
@login_required
def select_comparison():
    """
    Comparison Selection Interface:
    Allows user to select two medical reports for longitudinal differential analysis.
    For patients, automatically lists their own documents.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    patient_id = request.args.get("patient_id", type=int)

    if user_role == "patient":
        user = User.query.get(user_id)
        current_pat = get_or_create_patient_for_user(user)
        patient_id = current_pat.patient_id

    patients_list = []
    if user_role in ("admin", "reviewer", "hospital_staff", "lab_staff"):
        patients_list = Patient.query.order_by(Patient.full_name).all()

    documents = []
    selected_patient = None
    if patient_id:
        selected_patient = Patient.query.get(patient_id)
        if selected_patient:
            documents = (
                MedicalDocument.query.filter_by(patient_id=selected_patient.patient_id)
                .order_by(MedicalDocument.upload_timestamp.desc())
                .all()
            )

    return render_template(
        "comparison/select.html",
        patients=patients_list,
        selected_patient=selected_patient,
        documents=documents,
        user=session,
    )


@compare_bp.route("/<int:base_doc_id>/<int:target_doc_id>", methods=["GET"])
@login_required
def report_diff(base_doc_id: int, target_doc_id: int):
    """
    Deep Longitudinal Differential Analysis Cockpit:
    Performs side-by-side comparison of baseline vs follow-up medical reports,
    highlighting biomarker variances, unit mismatches, and clinical alerts.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    base_doc = MedicalDocument.query.get_or_404(base_doc_id)
    target_doc = MedicalDocument.query.get_or_404(target_doc_id)

    # Access control
    if not check_document_access(base_doc, user_id, user_role) or not check_document_access(target_doc, user_id, user_role):
        flash("Access Denied: You do not have permission to compare these reports.")
        return redirect(url_for("comparison.select_comparison")), 403

    try:
        comparison_data = compare_medical_reports(base_doc_id, target_doc_id)

        # Record in comparison history table
        summary_text = (
            f"Compared Doc #{base_doc_id} ('{base_doc.original_filename}') with "
            f"Doc #{target_doc_id} ('{target_doc.original_filename}'). "
            f"Matched {comparison_data['summary']['total_matched']} tests, "
            f"{comparison_data['summary']['significant_changes_count']} significant changes."
        )
        record_comparison_history(
            patient_id=base_doc.patient_id,
            base_doc_id=base_doc.document_id,
            target_doc_id=target_doc.document_id,
            performed_by=user_id,
            summary_text=summary_text,
            significant_changes=comparison_data["summary"]["significant_changes_count"],
        )

        # Audit log
        audit = AuditTrailLog(
            user_id=user_id,
            action_type="REPORT_COMPARISON",
            details=summary_text,
            ip_address=request.remote_addr,
            timestamp=datetime.utcnow(),
        )
        db.session.add(audit)
        db.session.commit()

        return render_template(
            "comparison/report_diff.html",
            diff=comparison_data,
            base_doc=base_doc,
            target_doc=target_doc,
            user=session,
        )

    except ValueError as ve:
        flash(f"Comparison Error: {str(ve)}")
        return redirect(url_for("comparison.select_comparison"))
    except Exception as e:
        db.session.rollback()
        flash(f"System error during comparison: {str(e)}")
        return redirect(url_for("comparison.select_comparison"))


@compare_bp.route("/api/<int:base_doc_id>/<int:target_doc_id>", methods=["GET"])
@login_required
def api_report_diff(base_doc_id: int, target_doc_id: int):
    """
    JSON API for automated and external programmatic comparison.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    base_doc = MedicalDocument.query.get_or_404(base_doc_id)
    target_doc = MedicalDocument.query.get_or_404(target_doc_id)

    if not check_document_access(base_doc, user_id, user_role) or not check_document_access(target_doc, user_id, user_role):
        return jsonify({"error": "Unauthorized"}), 403

    try:
        comparison_data = compare_medical_reports(base_doc_id, target_doc_id)
        return jsonify(comparison_data)
    except Exception as e:
        return jsonify({"error": str(e)}), 400
