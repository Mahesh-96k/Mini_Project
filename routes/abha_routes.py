from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session
from core.extensions import db
from models.document import MedicalDocument
from models.patient import Patient
from models.abha_link import ABHAProfile
from models.user import User
from routes.auth_routes import login_required, role_required
from services.abha_service import abha_service

abha_bp = Blueprint("abha_bp", __name__, url_prefix="/abha")


@abha_bp.route("/link/<int:patient_id>", methods=["GET"])
@login_required
def link_abha_view(patient_id):
    current_user = User.query.get(session.get("user_id"))
    patient = Patient.query.get_or_404(patient_id)

    # RBAC check: Patient can only view their own ABHA profile
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or patient.patient_id != pat.patient_id:
            flash("Unauthorized access to patient ABHA profile.", "danger")
            return redirect(url_for("patient.patient_dashboard"))

    profile = ABHAProfile.query.filter_by(patient_id=patient_id).first()

    return render_template(
        "abha/link.html",
        user=current_user,
        patient=patient,
        profile=profile,
    )


@abha_bp.route("/request-otp", methods=["POST"])
@login_required
def request_otp():
    data = request.get_json(silent=True) or request.form
    abha_number = data.get("abha_number", "")
    auth_method = data.get("auth_method", "mobile_otp")

    res = abha_service.request_abha_otp(abha_number, auth_method)
    return jsonify(res)


@abha_bp.route("/verify-otp", methods=["POST"])
@login_required
def verify_otp():
    data = request.get_json(silent=True) or request.form
    txn_id = data.get("txn_id")
    otp = data.get("otp")
    raw_pid = data.get("patient_id")
    try:
        patient_id = int(raw_pid) if raw_pid is not None else None
    except (ValueError, TypeError):
        patient_id = None

    if not txn_id or not otp or not patient_id:
        return jsonify({"success": False, "error": "Missing required fields: txn_id, otp, patient_id"}), 400

    current_user = User.query.get(session.get("user_id"))
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Unauthorized action."}), 403

    res = abha_service.verify_abha_otp(txn_id, otp, patient_id)
    return jsonify(res)


@abha_bp.route("/verify-document/<int:doc_id>", methods=["POST"])
@login_required
def verify_document_against_abha(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

    res = abha_service.verify_document_against_abha(doc_id)
    return jsonify(res)


@abha_bp.route("/api/profile/<int:patient_id>")
@login_required
def api_profile(patient_id):
    current_user = User.query.get(session.get("user_id"))
    patient = Patient.query.get_or_404(patient_id)

    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or patient.patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

    profile = abha_service.get_patient_abha_profile(patient_id)
    return jsonify({"success": True, "patient_id": patient_id, "profile": profile})
