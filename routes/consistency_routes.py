import json
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, abort

from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, PrescriptionConsistencyRecord
from routes.auth_routes import login_required
from routes.document_routes import check_document_access
from services.prescription_service import (
    check_prescription_consistency,
    extract_prescription_details,
    check_prescription_authenticity,
)
from services.document_service import get_or_create_patient_for_user

consistency_bp = Blueprint("consistency", __name__, url_prefix="/consistency")


@consistency_bp.route("", methods=["GET"])
@login_required
def select_consistency_check():
    """
    Consistency Engine Hub:
    Allows user to select a prescription and a corresponding lab report / discharge summary
    for cross-document reconciliation.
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

    prescriptions = []
    clinical_reports = []
    selected_patient = None

    if patient_id:
        selected_patient = Patient.query.get(patient_id)
        if selected_patient:
            prescriptions = (
                MedicalDocument.query.filter_by(patient_id=selected_patient.patient_id)
                .filter(MedicalDocument.document_type.in_(["prescription", "discharge_summary"]))
                .order_by(MedicalDocument.upload_timestamp.desc())
                .all()
            )
            clinical_reports = (
                MedicalDocument.query.filter_by(patient_id=selected_patient.patient_id)
                .filter(MedicalDocument.document_type.in_(["lab_report", "discharge_summary"]))
                .order_by(MedicalDocument.upload_timestamp.desc())
                .all()
            )

    recent_checks = []
    if selected_patient:
        recent_checks = (
            PrescriptionConsistencyRecord.query.filter_by(patient_id=selected_patient.patient_id)
            .order_by(PrescriptionConsistencyRecord.checked_at.desc())
            .limit(10)
            .all()
        )

    return render_template(
        "consistency/select.html",
        patients=patients_list,
        selected_patient=selected_patient,
        prescriptions=prescriptions,
        clinical_reports=clinical_reports,
        recent_checks=recent_checks,
        user=session,
    )


@consistency_bp.route("/check", methods=["POST"])
@login_required
def run_consistency_check():
    """
    Executes cross-document consistency reconciliation between a prescription and a lab report.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    rx_id = request.form.get("rx_doc_id", type=int)
    clinical_id = request.form.get("clinical_doc_id", type=int)

    if not rx_id or not clinical_id:
        flash("Please select both a prescription and a clinical report.")
        return redirect(url_for("consistency.select_consistency_check"))

    rx_doc = MedicalDocument.query.get_or_404(rx_id)
    clinical_doc = MedicalDocument.query.get_or_404(clinical_id)

    if not check_document_access(rx_doc, user_id, user_role) or not check_document_access(clinical_doc, user_id, user_role):
        flash("Access Denied: You do not have permission to access one or both documents.")
        return redirect(url_for("consistency.select_consistency_check")), 403

    try:
        result = check_prescription_consistency(rx_id, clinical_id)

        # Audit log
        audit = AuditTrailLog(
            user_id=user_id,
            action_type="PRESCRIPTION_CONSISTENCY_CHECK",
            details=(
                f"Reconciled Prescription #{rx_id} with Clinical Doc #{clinical_id}. "
                f"Score: {result['consistency_score']}/100 [{result['consistency_status']}]."
            ),
            ip_address=request.remote_addr,
            timestamp=datetime.utcnow(),
        )
        db.session.add(audit)
        db.session.commit()

        flash(f"Consistency check completed. Score: {result['consistency_score']}/100 ({result['consistency_status'].upper()}).")
        return redirect(url_for("consistency.view_check_results", check_id=result["check_id"]))

    except ValueError as ve:
        flash(f"Consistency Check Error: {str(ve)}")
        return redirect(url_for("consistency.select_consistency_check"))
    except Exception as e:
        db.session.rollback()
        flash(f"System error during consistency check: {str(e)}")
        return redirect(url_for("consistency.select_consistency_check"))


@consistency_bp.route("/results/<int:check_id>", methods=["GET"])
@login_required
def view_check_results(check_id: int):
    """
    Detailed Prescription Reconciliation Cockpit:
    Displays patient match status, timeline validation, ordered vs completed tests,
    consistency score, and findings.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    record = PrescriptionConsistencyRecord.query.get_or_404(check_id)

    if not check_document_access(record.prescription_doc, user_id, user_role) or not check_document_access(record.clinical_doc, user_id, user_role):
        flash("Access Denied: Unauthorized.")
        return redirect(url_for("consistency.select_consistency_check")), 403

    findings = []
    if record.findings_json:
        try:
            findings = json.loads(record.findings_json)
        except Exception:
            findings = []

    rx_details = extract_prescription_details(record.prescription_doc)
    authenticity = check_prescription_authenticity(record.prescription_doc, rx_details)

    return render_template(
        "consistency/result.html",
        record=record,
        findings=findings,
        rx_details=rx_details,
        authenticity=authenticity,
        user=session,
    )


@consistency_bp.route("/api/check/<int:rx_id>/<int:doc_id>", methods=["GET"])
@login_required
def api_check_consistency(rx_id: int, doc_id: int):
    """
    JSON API for programmatic prescription reconciliation.
    """
    user_id = session.get("user_id")
    user_role = session.get("role", "patient")

    rx_doc = MedicalDocument.query.get_or_404(rx_id)
    clinical_doc = MedicalDocument.query.get_or_404(doc_id)

    if not check_document_access(rx_doc, user_id, user_role) or not check_document_access(clinical_doc, user_id, user_role):
        return jsonify({"error": "Unauthorized"}), 403

    try:
        result = check_prescription_consistency(rx_id, doc_id)
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 400
