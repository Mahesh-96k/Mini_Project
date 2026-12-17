import os
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, send_file, abort

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument
from routes.auth_routes import login_required, role_required
from services.patient_service import (
    get_patient_timeline,
    get_patient_lab_trends,
    get_patient_prescriptions,
    get_patient_diagnoses,
    check_patient_cross_report_consistency,
    check_patient_access,
)
from services.document_service import get_or_create_patient_for_user

patient_bp = Blueprint("patient", __name__, url_prefix="/patients")


@patient_bp.route("", methods=["GET"])
@login_required
@role_required("admin", "reviewer", "hospital_staff", "lab_staff")
def list_patients():
    """
    Patient Directory: accessible by clinical and administrative staff.
    Allows searching by Patient Name or Global PID.
    """
    search_query = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)

    query = Patient.query
    if search_query:
        term = f"%{search_query}%"
        query = query.filter(
            (Patient.full_name.ilike(term)) | (Patient.global_pid.ilike(term))
        )

    pagination = query.order_by(Patient.created_at.desc()).paginate(
        page=page, per_page=20, error_out=False
    )

    return render_template(
        "patient/list.html",
        pagination=pagination,
        patients=pagination.items,
        search_query=search_query,
        user=session,
    )


@patient_bp.route("/my-timeline", methods=["GET"])
@login_required
def my_timeline():
    """
    Convenience redirect for the currently logged-in patient to view their own longitudinal history.
    """
    user_id = session.get("user_id")
    user = User.query.get(user_id)
    if not user:
        flash("User session invalid.")
        return redirect(url_for("auth.login"))

    patient = get_or_create_patient_for_user(user)
    return redirect(url_for("patient.patient_timeline", patient_id=patient.patient_id))


@patient_bp.route("/<int:patient_id>/timeline", methods=["GET"])
@login_required
def patient_timeline(patient_id: int):
    """
    Longitudinal Medical History Timeline:
    Displays chronological lab tests, prescriptions, diagnoses, and medical documents
    with verification status badges and forensic fraud indicators.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if not check_patient_access(patient_id, user_id, user_role):
        flash("Access Denied: You do not have permission to view this patient's medical records.")
        return redirect(url_for("auth.patient_dashboard") if user_role == "patient" else url_for("patient.list_patients")), 403

    patient = Patient.query.get_or_404(patient_id)
    event_type = request.args.get("type", "all").strip().lower()
    date_from_raw = request.args.get("date_from", "").strip()
    date_to_raw = request.args.get("date_to", "").strip()

    date_from = None
    date_to = None
    if date_from_raw:
        try:
            date_from = datetime.strptime(date_from_raw, "%Y-%m-%d")
        except ValueError:
            pass

    if date_to_raw:
        try:
            date_to = datetime.strptime(date_to_raw, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        except ValueError:
            pass

    timeline_events = get_patient_timeline(
        patient_id=patient.patient_id,
        event_type=event_type,
        date_from=date_from,
        date_to=date_to,
    )

    # Compute high-level summary metrics
    total_docs = patient.documents.count()
    verified_docs = patient.documents.filter_by(verification_status="verified").count()
    high_risk_docs = patient.documents.filter(
        MedicalDocument.tamper_risk_level.in_(["high", "critical"])
    ).count()

    metrics = {
        "total_documents": total_docs,
        "verified_documents": verified_docs,
        "high_risk_documents": high_risk_docs,
    }

    consistency = check_patient_cross_report_consistency(patient.patient_id)

    return render_template(
        "patient/timeline.html",
        patient=patient,
        events=timeline_events,
        event_type=event_type,
        date_from_raw=date_from_raw,
        date_to_raw=date_to_raw,
        metrics=metrics,
        consistency=consistency,
        user=session,
    )


@patient_bp.route("/<int:patient_id>/trends", methods=["GET"])
@login_required
def lab_trends(patient_id: int):
    """
    Interactive Laboratory Test Trend Graphs:
    Visualizes numeric biomarker progressions (Fasting Glucose, HbA1c, Cholesterol, Hemoglobin, etc.)
    across historical reports with normal reference range shading.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if not check_patient_access(patient_id, user_id, user_role):
        flash("Access Denied: You do not have permission to view clinical trends for this patient.")
        return redirect(url_for("auth.patient_dashboard") if user_role == "patient" else url_for("patient.list_patients")), 403

    patient = Patient.query.get_or_404(patient_id)
    target_test = request.args.get("test", "all").strip()

    trends = get_patient_lab_trends(patient_id=patient.patient_id, target_test=target_test)

    return render_template(
        "patient/trends.html",
        patient=patient,
        trends=trends,
        target_test=target_test,
        user=session,
    )


@patient_bp.route("/api/<int:patient_id>/trends-data", methods=["GET"])
@login_required
def api_trends_data(patient_id: int):
    """
    JSON API for powering Chart.js or dynamic frontend trend graphs.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if not check_patient_access(patient_id, user_id, user_role):
        return jsonify({"error": "Unauthorized"}), 403

    target_test = request.args.get("test", "all").strip()
    trends = get_patient_lab_trends(patient_id=patient_id, target_test=target_test)
    return jsonify(trends)


@patient_bp.route("/<int:patient_id>/prescriptions", methods=["GET"])
@login_required
def prescription_history(patient_id: int):
    """
    Prescription & Medication History view.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if not check_patient_access(patient_id, user_id, user_role):
        flash("Access Denied: Unauthorized.")
        return redirect(url_for("auth.patient_dashboard") if user_role == "patient" else url_for("patient.list_patients")), 403

    patient = Patient.query.get_or_404(patient_id)
    prescriptions = get_patient_prescriptions(patient_id=patient.patient_id)

    return render_template(
        "patient/prescriptions.html",
        patient=patient,
        prescriptions=prescriptions,
        user=session,
    )


@patient_bp.route("/documents/<int:doc_id>/download", methods=["GET"])
@login_required
def download_document(doc_id: int):
    """
    Secure Document Download:
    Validates user authentication, role ownership, verifies file existence,
    and logs the download event into the enterprise audit trail.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    doc = MedicalDocument.query.get_or_404(doc_id)

    # Check access permission
    from routes.document_routes import check_document_access
    if not check_document_access(doc, user_id, user_role):
        flash("Access Denied: You are not authorized to download this medical report.")
        return redirect(url_for("document.list_documents")), 403

    if not os.path.exists(doc.file_path):
        flash("File Error: The requested report file is not available on the secure storage server.")
        return redirect(url_for("document.view_extraction", doc_id=doc.document_id)), 404

    # Log to Audit Trail
    audit = AuditTrailLog(
        user_id=user_id,
        action_type="DOCUMENT_DOWNLOAD",
        details=f"User downloaded file '{doc.original_filename}' (Doc #{doc.document_id}, SHA-256: {doc.sha256_hash[:16]}...).",
        ip_address=request.remote_addr,
        timestamp=datetime.utcnow(),
    )
    db.session.add(audit)
    db.session.commit()

    return send_file(
        doc.file_path,
        as_attachment=True,
        download_name=doc.original_filename,
        mimetype=doc.mime_type,
    )


@patient_bp.route("/<int:patient_id>/diagnoses", methods=["GET"])
@login_required
def diagnosis_history(patient_id: int):
    """Diagnosis History Tracking view for a patient."""
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if not check_patient_access(patient_id, user_id, user_role):
        flash("Access Denied: Unauthorized.")
        return redirect(url_for("auth.patient_dashboard") if user_role == "patient" else url_for("patient.list_patients")), 403

    patient = Patient.query.get_or_404(patient_id)
    diagnoses = get_patient_diagnoses(patient_id=patient.patient_id)

    return render_template(
        "patient/diagnoses.html",
        patient=patient,
        diagnoses=diagnoses,
        user=session,
    )


@patient_bp.route("/api/<int:patient_id>/diagnoses", methods=["GET"])
@login_required
def api_patient_diagnoses(patient_id: int):
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if not check_patient_access(patient_id, user_id, user_role):
        return jsonify({"error": "Unauthorized"}), 403

    return jsonify({
        "success": True,
        "patient_id": patient_id,
        "diagnoses": get_patient_diagnoses(patient_id),
    })


@patient_bp.route("/api/<int:patient_id>/consistency", methods=["GET"])
@login_required
def api_patient_consistency(patient_id: int):
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    if not check_patient_access(patient_id, user_id, user_role):
        return jsonify({"error": "Unauthorized"}), 403

    return jsonify(check_patient_cross_report_consistency(patient_id))
