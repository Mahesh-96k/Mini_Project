from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session, abort
from core.extensions import db
from models.document import MedicalDocument
from models.patient import Patient
from models.user import User
from models.national_registry import DoctorRegistryEntry, HospitalRegistryEntry, RegistryVerificationAudit
from routes.auth_routes import login_required
from services.national_registry_service import registry_service

registry_bp = Blueprint("registry", __name__, url_prefix="/registry")


@registry_bp.route("/dashboard", methods=["GET"])
@login_required
def dashboard():
    registry_service.seed_default_registries()
    current_user = User.query.get(session.get("user_id"))

    doctors = DoctorRegistryEntry.query.order_by(DoctorRegistryEntry.full_name.asc()).all()
    hospitals = HospitalRegistryEntry.query.order_by(HospitalRegistryEntry.hospital_name.asc()).all()
    recent_audits = (
        RegistryVerificationAudit.query.order_by(RegistryVerificationAudit.verified_at.desc()).limit(20).all()
    )

    return render_template(
        "registry/dashboard.html",
        user=current_user,
        doctors=doctors,
        hospitals=hospitals,
        recent_audits=recent_audits,
    )


@registry_bp.route("/inspect/<int:doc_id>", methods=["GET"])
@login_required
def inspect_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    # RBAC check: Patient can only inspect their own documents
    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            flash("Unauthorized access to document registry verification.", "danger")
            return redirect(url_for("patient.patient_dashboard"))

    audit = RegistryVerificationAudit.query.filter_by(document_id=doc_id).first()
    if not audit:
        # Run verification automatically if not yet checked
        res = registry_service.verify_document_registries(doc_id)
        audit = RegistryVerificationAudit.query.filter_by(document_id=doc_id).first()

    return render_template(
        "registry/inspect.html",
        user=current_user,
        doc=doc,
        audit=audit,
    )


@registry_bp.route("/verify/<int:doc_id>", methods=["POST"])
@login_required
def verify_document(doc_id):
    current_user = User.query.get(session.get("user_id"))
    doc = MedicalDocument.query.get_or_404(doc_id)

    if current_user.role == "patient":
        pat = Patient.query.filter_by(user_id=current_user.user_id).first()
        if not pat or doc.patient_id != pat.patient_id:
            return jsonify({"success": False, "error": "Unauthorized"}), 403

    res = registry_service.verify_document_registries(doc_id)
    if request.is_json:
        return jsonify(res)

    flash("National registry verification completed.", "info")
    return redirect(url_for("registry.inspect_document", doc_id=doc_id))


@registry_bp.route("/api/lookup/doctor", methods=["GET"])
@login_required
def api_lookup_doctor():
    query = request.args.get("query", "").strip()
    name = request.args.get("name", "").strip()
    reg = request.args.get("reg", "").strip()

    if name or reg:
        res = registry_service.verify_doctor(doctor_name=name or None, reg_number=reg or None)
    elif any(char.isdigit() for char in query):
        res = registry_service.verify_doctor(reg_number=query)
    else:
        res = registry_service.verify_doctor(doctor_name=query)
    return jsonify(res)


@registry_bp.route("/api/lookup/hospital", methods=["GET"])
@login_required
def api_lookup_hospital():
    query = request.args.get("query", "").strip()
    name = request.args.get("name", "").strip()
    rohini = request.args.get("rohini", "").strip()

    if name or rohini:
        res = registry_service.verify_hospital(hospital_name=name or None, rohini_id=rohini or None)
    elif "ROHINI" in query.upper() or any(char.isdigit() for char in query):
        res = registry_service.verify_hospital(rohini_id=query)
    else:
        res = registry_service.verify_hospital(hospital_name=query)
    return jsonify(res)
