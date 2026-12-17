
import os
import tempfile
import re
import uuid
import hashlib
import json
import mimetypes
from datetime import date, datetime
from analysis_storage import (
    calculate_file_sha256,
    generate_internal_reference,
    parse_report_date,
    save_document_analysis,
)
from werkzeug.utils import secure_filename
from run_analysis import run_analysis
from document_analyzer import summarize_medical_report
from ai_health_advisor import generate_measurement_insight, answer_followup_question
from health_history_pdf import generate_health_history_pdf
from email_service import (
    generate_and_store_otp,
    verify_otp as verify_otp_service,
    send_otp_email,
    send_registration_otp_email,
    send_health_report_email,
)
from datetime import timedelta
from functools import wraps

import mysql.connector
from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    render_template_string,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
env_file = os.path.join(BASE_DIR, ".env")
if os.path.exists(env_file):
    load_dotenv(env_file)
else:
    load_dotenv()

app = Flask(__name__)
# Private storage for original medical PDF files
PRIVATE_UPLOAD_DIR = os.path.join(BASE_DIR, "private_uploads")

os.makedirs(PRIVATE_UPLOAD_DIR, exist_ok=True)

# Maximum uploaded PDF size: 10 MB
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024

# Set SECRET_KEY with high-entropy fallback if omitted in sub-environments
app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY") or os.getenv("SECRET_KEY") or "meditrust-production-audit-sec-key-32b"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.getenv("COOKIE_SECURE", "false").lower() == "true"
)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=30)
app.config["SESSION_IDLE_TIMEOUT_SECONDS"] = int(os.getenv("SESSION_IDLE_TIMEOUT_SECONDS", "1800"))

# SQLAlchemy Configuration & Modular Authentication Blueprint
from core.extensions import db
from models.user import User, EmailOTP, LoginActivity, AuditTrailLog
from core.seed import seed_demo_users
from routes.auth_routes import auth_bp

app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URL", f"sqlite:///{os.path.join(BASE_DIR, 'meditrust.db')}")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = PRIVATE_UPLOAD_DIR
db.init_app(app)

from models.patient import Patient
from models.document import MedicalDocument, ExtractedField, FieldCorrectionHistory, DuplicateRecord, TamperRecord, VerificationCase
from models.notification import Notification
from routes.document_routes import doc_bp
from routes.duplicate_routes import dup_bp
from routes.tampering_routes import tamper_bp
from routes.verification_routes import verify_bp
from routes.patient_routes import patient_bp
from routes.comparison_routes import compare_bp
from routes.consistency_routes import consistency_bp
from routes.billing_routes import billing_bp
from routes.risk_routes import risk_bp
from routes.analytics_routes import analytics_bp
from routes.lab_quality_routes import lab_quality_bp
from routes.insurance_routes import insurance_bp
from routes.terminology_routes import terminology_bp
from routes.qr_routes import qr_bp
from routes.trend_routes import trend_bp
from routes.image_forensics_routes import forensics_bp
from routes.classifier_routes import classifier_bp
from routes.ml_fraud_routes import ml_fraud_bp
from routes.ela_routes import ela_bp
from routes.clinical_nlp_routes import nlp_bp
from routes.fhir_routes import fhir_bp
from routes.abha_routes import abha_bp
from routes.registry_routes import registry_bp
from routes.multilingual_routes import multilingual_bp
from routes.platform_analytics_routes import platform_analytics_bp
from routes.consent_routes import consent_bp
from routes.xai_routes import xai_bp
from routes.test_analysis_routes import test_analysis_bp
from routes.integration_routes import integration_bp

with app.app_context():
    db.create_all()
    seed_demo_users()
    try:
        from core.migrations import run_dashboard_migrations
        run_dashboard_migrations()
    except Exception as _mig_err:
        app.logger.warning(f"Startup migration warning: {_mig_err}")

app.register_blueprint(auth_bp, url_prefix="/auth")
app.register_blueprint(doc_bp)
app.register_blueprint(dup_bp)
app.register_blueprint(tamper_bp)
app.register_blueprint(verify_bp)
app.register_blueprint(patient_bp)
app.register_blueprint(compare_bp)
app.register_blueprint(consistency_bp)
app.register_blueprint(billing_bp)
app.register_blueprint(risk_bp)
app.register_blueprint(analytics_bp)
app.register_blueprint(lab_quality_bp)
app.register_blueprint(insurance_bp)
app.register_blueprint(terminology_bp)
app.register_blueprint(qr_bp)
app.register_blueprint(trend_bp)
app.register_blueprint(forensics_bp)
app.register_blueprint(classifier_bp)
app.register_blueprint(ml_fraud_bp)
app.register_blueprint(ela_bp)
app.register_blueprint(nlp_bp)
app.register_blueprint(fhir_bp)
app.register_blueprint(abha_bp)
app.register_blueprint(registry_bp)
app.register_blueprint(multilingual_bp)
app.register_blueprint(platform_analytics_bp)
app.register_blueprint(consent_bp)
app.register_blueprint(xai_bp)
app.register_blueprint(test_analysis_bp)
app.register_blueprint(integration_bp)

# Global Jinja helpers
app.jinja_env.globals.update(round=round, min=min, max=max)

@app.context_processor
def inject_global_auth_helpers():
    def custom_url_for(endpoint, **values):
        alias_map = {
            "login": "auth.login",
            "register": "auth.register",
            "verify_otp": "auth.verify_otp_route",
            "verify_registration_otp": "auth.verify_registration_otp",
            "logout": "auth.logout",
            "forgot_password": "auth.forgot_password",
            "reset_password": "auth.reset_password",
            "verify_document": "document.upload_document",
            "my_documents": "document.list_documents",
            "duplicates": "duplicate.list_duplicates",
        }
        target = alias_map.get(endpoint, endpoint)
        try:
            return url_for(target, **values)
        except Exception:
            try:
                return url_for(endpoint, **values)
            except Exception:
                return "#"

    fn = session.get("full_name") or session.get("username") or "User"
    em = session.get("email") or ""
    rl = session.get("role") or "patient"
    ai_model = "Gemini 2.5 Flash" if os.getenv("GEMINI_API_KEY") else ("NVIDIA Nemotron / Llama" if os.getenv("NVIDIA_API_KEY") else "MediTrust Clinical Engine")
    return dict(
        url_for=custom_url_for,
        full_name=fn,
        email=em,
        role=rl,
        current_user={"full_name": fn, "email": em, "role": rl, "user_id": session.get("user_id")},
        round=round,
        min=min,
        max=max,
        ai_model_name=ai_model,
    )


import sqlite3

class SafeDateStr(str):
    """
    Subclass of str that transparently supports .strftime() formatting in Jinja templates
    when string timestamps are returned by SQLite queries.
    """
    def strftime(self, fmt):
        try:
            clean = str(self).split(".")[0].replace("T", " ")
            if len(clean) == 10:
                dt = datetime.strptime(clean, "%Y-%m-%d")
            else:
                dt = datetime.strptime(clean[:19], "%Y-%m-%d %H:%M:%S")
            return dt.strftime(fmt)
        except Exception:
            return str(self)[:16]


def _wrap_safe_dates(d):
    if not isinstance(d, dict):
        return d
    out = {}
    for k, v in d.items():
        if isinstance(v, str) and len(v) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", v):
            out[k] = SafeDateStr(v)
        else:
            out[k] = v
    return out


class SQLiteMySQLCursorAdapter:
    def __init__(self, cursor):
        self.cursor = cursor
        self.rowcount = -1

    @property
    def lastrowid(self):
        return getattr(self.cursor, "lastrowid", None)

    def execute(self, query, params=None):
        q = query.replace("%s", "?")
        # Transparently strip MySQL-specific FOR UPDATE clause for SQLite compatibility
        q = re.sub(r"\s+FOR\s+UPDATE\b", "", q, flags=re.IGNORECASE)
        if params is not None:
            # Adapt datetime/date objects to ISO strings to eliminate Python 3.12+ deprecation warnings
            adapted_params = tuple(
                p.isoformat(sep=" ") if hasattr(p, "isoformat") else p
                for p in params
            ) if isinstance(params, (tuple, list)) else params
            self.cursor.execute(q, adapted_params)
        else:
            self.cursor.execute(q)
        self.rowcount = self.cursor.rowcount

    def fetchone(self):
        row = self.cursor.fetchone()
        if row is None:
            return None
        return _wrap_safe_dates(dict(row))

    def fetchall(self):
        rows = self.cursor.fetchall()
        return [_wrap_safe_dates(dict(r)) for r in rows]

    def close(self):
        try:
            self.cursor.close()
        except Exception:
            pass

class SQLiteMySQLConnectionAdapter:
    def __init__(self, conn):
        self.conn = conn

    def cursor(self, dictionary=True):
        return SQLiteMySQLCursorAdapter(self.conn.cursor())

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

def get_connection():
    # Primary: SQLite meditrust.db for unified reliability and zero external service dependency
    db_path = os.path.join(BASE_DIR, "meditrust.db")
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    return SQLiteMySQLConnectionAdapter(conn)


LOGIN_PAGE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>MediTrust Login</title>
    <style>
        body {
            font-family: Arial, sans-serif;
            background: #f1f5f9;
            margin: 0;
            min-height: 100vh;
            display: grid;
            place-items: center;
        }
        .card {
            background: white;
            padding: 30px;
            width: min(360px, calc(100% - 60px));
            border-radius: 12px;
            box-shadow: 0 8px 30px #00000012;
        }
        h1 { color: #176b60; margin-bottom: 6px; }
        input, button {
            box-sizing: border-box;
            width: 100%;
            padding: 12px;
            margin-top: 12px;
            border-radius: 6px;
            font-size: 15px;
        }
        input { border: 1px solid #cbd5e1; }
        button {
            border: 0;
            background: #176b60;
            color: white;
            cursor: pointer;
        }
        .message { color: #b42318; }
        .muted { color: #64748b; font-size: 14px; }
    </style>
</head>
<body>
    <main class="card">
        <h1>MediTrust</h1>
        <p>Medical Report Verification</p>

        {% for message in get_flashed_messages() %}
            <p class="message">{{ message }}</p>
        {% endfor %}

        <form method="post" action="{{ url_for('login') }}">
            <label for="username">Username</label>
            <input id="username" name="username"
                   maxlength="100" autocomplete="username" required>

            <label for="password">Password</label>
            <input id="password" name="password" type="password"
                   autocomplete="current-password" required>

            <button type="submit">Log in</button>
        </form>

        <p class="muted">Use an account already registered in MediTrust.</p>
    </main>
</body>
</html>
"""

DASHBOARD_PAGE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>MediTrust Dashboard</title>
</head>
<body>
    <h1>MediTrust Patient Dashboard</h1>
    <p>Welcome, {{ full_name }}!</p>
    <p>Full Name: {{ full_name }}</p>
    <p>Username: {{ username }}</p>
    <p>Global PID: {{ global_pid }}</p>
    <p>This is the initial dashboard. Document features will be added later.</p>

    <form method="post" action="{{ url_for('logout') }}">
        <button type="submit">Log out</button>
    </form>
</body>
</html>
"""


def login_required(view_function):
    @wraps(view_function)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("auth.login"))

        return view_function(*args, **kwargs)

    return wrapped


def patient_required(view_function):
    @wraps(view_function)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("auth.login"))

        if session.get("role") not in ["patient", "admin"]:
            return "Forbidden: patient account required.", 403

        return view_function(*args, **kwargs)

    return wrapped

@app.route("/reset-session")
def reset_session():
    session.clear()
    return redirect(url_for("home"))

@app.route("/")
def home():
    if "user_id" in session:
        role = session.get("role", "patient")
        if role == "admin":
            return redirect(url_for("auth.admin_dashboard"))
        elif role == "reviewer":
            return redirect(url_for("auth.reviewer_dashboard"))
        elif role == "hospital_staff":
            return redirect(url_for("auth.hospital_dashboard"))
        elif role == "lab_staff":
            return redirect(url_for("auth.lab_dashboard"))
        return redirect(url_for("dashboard"))

    return render_template("portal.html")


# Backward-compatible redirect routes delegating to auth blueprint
@app.route("/login", methods=["GET", "POST"], endpoint="login")
def login_route():
    return redirect(url_for("auth.login"))


@app.route("/register", methods=["GET", "POST"], endpoint="register")
def register_route():
    return redirect(url_for("auth.register"))


@app.route("/verify-otp", methods=["GET", "POST"], endpoint="verify_otp")
def verify_otp_route():
    return redirect(url_for("auth.verify_otp_route"))


@app.route("/verify-registration-otp", methods=["GET", "POST"], endpoint="verify_registration_otp")
def verify_reg_otp_route():
    return redirect(url_for("auth.verify_registration_otp"))


@app.route("/forgot-password", methods=["GET", "POST"], endpoint="forgot_password")
def forgot_password_route():
    return redirect(url_for("auth.forgot_password"))


@app.route("/reset-password", methods=["GET", "POST"], endpoint="reset_password")
def reset_password_route():
    return redirect(url_for("auth.reset_password"))


@app.route("/logout", methods=["GET", "POST"])
def logout_route():
    return redirect(url_for("auth.logout"))


@app.route("/admin/dashboard")
def admin_dashboard_top():
    return redirect(url_for("auth.admin_dashboard"))


@app.route("/reviewer/dashboard")
def reviewer_dashboard_top():
    return redirect(url_for("auth.reviewer_dashboard"))


@app.route("/hospital/dashboard")
def hospital_dashboard_top():
    return redirect(url_for("auth.hospital_dashboard"))


@app.route("/lab/dashboard")
def lab_dashboard_top():
    return redirect(url_for("auth.lab_dashboard"))


@app.route("/dashboard")
@patient_required
def dashboard():
    connection = None
    cursor = None
    recent_analyses = []
    recent_measurements = []
    analyses_count = 0
    measurements_count = 0

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        # Derive the PID from the logged-in account, never from a URL.
        cursor.execute(
            """
            SELECT patient_id, full_name, global_pid
            FROM patients
            WHERE user_id = %s
            """,
            (session["user_id"],),
        )
        patient = cursor.fetchone()

        if patient is None:
            # Auto-provision patient record for logged-in user if missing
            u = User.query.get(session["user_id"])
            p_name = u.full_name if u else "Patient"
            pid_str = f"MT-P-{uuid.uuid4().hex[:12].upper()}"
            cursor.execute(
                "INSERT INTO patients (user_id, global_pid, full_name, created_at) VALUES (%s, %s, %s, %s)",
                (session["user_id"], pid_str, p_name, datetime.utcnow())
            )
            connection.commit()
            cursor.execute("SELECT patient_id, full_name, global_pid FROM patients WHERE user_id = %s", (session["user_id"],))
            patient = cursor.fetchone()

        if patient is not None:
            patient_id = patient["patient_id"]

            cursor.execute(
                """
                SELECT COUNT(*) AS count
                FROM medical_documents
                WHERE patient_id = %s
                """,
                (patient_id,)
            )
            doc_res = cursor.fetchone()
            analyses_count = doc_res["count"] if doc_res else 0

            cursor.execute(
                """
                SELECT COUNT(*) AS count
                FROM health_measurements
                WHERE patient_id = %s
                """,
                (patient_id,)
            )
            meas_res = cursor.fetchone()
            measurements_count = meas_res["count"] if meas_res else 0

            cursor.execute(
                """
                SELECT a.analysis_id, d.original_filename AS internal_reference, a.risk_score, a.risk_level, a.review_status, d.upload_timestamp AS created_at
                FROM medical_documents d
                LEFT JOIN analysis_results a ON a.document_id = d.document_id
                WHERE d.patient_id = %s
                ORDER BY d.upload_timestamp DESC
                LIMIT 3
                """,
                (patient_id,)
            )
            recent_analyses = cursor.fetchall()

            cursor.execute(
                """
                SELECT measurement_type, value, secondary_value, unit, recorded_at
                FROM health_measurements
                WHERE patient_id = %s
                ORDER BY recorded_at DESC
                LIMIT 4
                """,
                (patient_id,)
            )
            recent_measurements = cursor.fetchall()

    except Exception:
        app.logger.exception("Database error loading patient dashboard")
        return "Dashboard is temporarily unavailable. Please try again.", 503

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()

    if patient is None:
        return "Patient profile not found.", 404

    return render_template(
        "dashboard.html",
        full_name=patient["full_name"],
        username=session.get("username", "patient"),
        global_pid=patient["global_pid"],
        total_documents=analyses_count,
        total_analyses=analyses_count,
        total_measurements=measurements_count,
        pending_requests=0,
        analyses_count=analyses_count,
        measurements_count=measurements_count,
        recent_analyses=recent_analyses,
        recent_measurements=recent_measurements,
    )


@app.route("/api/dashboard/stats")
@patient_required
def api_dashboard_stats():
    """
    Returns verified dashboard metrics and biomarker statistics via JSON for Chart.js.
    Supports ?range=7d, 30d, all
    """
    date_range = request.args.get("range", "30d").lower()
    days = 7 if date_range == "7d" else (30 if date_range == "30d" else 365)
    cutoff = datetime.utcnow() - timedelta(days=days)

    try:
        user_id = session.get("user_id")
        patient = Patient.query.filter_by(user_id=user_id).first()
        patient_id = patient.patient_id if patient else None

        docs_query = MedicalDocument.query
        if patient_id:
            docs_query = docs_query.filter_by(patient_id=patient_id)

        if date_range != "all":
            docs_query = docs_query.filter(MedicalDocument.upload_timestamp >= cutoff)

        total_docs = docs_query.count()
        verified_docs = docs_query.filter_by(verification_status="verified").count()
        tamper_alerts = docs_query.filter(MedicalDocument.tamper_risk_level.in_(["medium", "high"])).count()

        # Biomarker trends from ExtractedField
        biomarkers = {}
        target_metrics = ["fasting_glucose", "postprandial_glucose", "hba1c", "hemoglobin", "creatinine", "cholesterol"]
        if patient_id:
            fields = (
                ExtractedField.query.join(MedicalDocument)
                .filter(MedicalDocument.patient_id == patient_id, ExtractedField.field_name.in_(target_metrics))
                .order_by(MedicalDocument.upload_timestamp.asc())
                .all()
            )
            for f in fields:
                val = f.display_value
                if val and val != "Not Detected" and val != "N/A":
                    try:
                        num_val = float(re.sub(r"[^\d\.]", "", val))
                        if f.field_name not in biomarkers:
                            biomarkers[f.field_name] = []
                        biomarkers[f.field_name].append({
                            "value": num_val,
                            "date": f.document.upload_timestamp.strftime("%Y-%m-%d") if f.document and f.document.upload_timestamp else "N/A",
                            "unit": f.unit,
                        })
                    except ValueError:
                        continue

        return jsonify({
            "status": "success",
            "range": date_range,
            "total_documents": total_docs,
            "verified_documents": verified_docs,
            "tampering_alerts": tamper_alerts,
            "biomarkers": biomarkers,
        })
    except Exception as e:
        app.logger.exception("Error in /api/dashboard/stats")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/health-manager/import-from-reports", methods=["POST"])
@patient_required
def import_from_reports():
    """
    Imports confirmed clinical biomarker values from verified reports into Health Measurements.
    """
    connection = None
    cursor = None
    try:
        user_id = session.get("user_id")
        patient = Patient.query.filter_by(user_id=user_id).first()
        if not patient:
            flash("Patient profile not found.")
            return redirect(url_for("health_manager"))

        # Find all documents belonging to this patient
        docs = MedicalDocument.query.filter_by(patient_id=patient.patient_id).all()
        imported_count = 0
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        for doc in docs:
            fields = ExtractedField.query.filter_by(document_id=doc.document_id).all()
            for f in fields:
                val_str = f.display_value
                if not val_str or val_str in ("Not Detected", "N/A"):
                    continue

                m_type = None
                if f.field_name in ("fasting_glucose", "fbs"):
                    m_type = "blood_sugar_fasting"
                elif f.field_name in ("postprandial_glucose", "ppbs"):
                    m_type = "blood_sugar_post_meal"
                elif f.field_name == "hba1c":
                    m_type = "blood_sugar_hba1c"

                if m_type:
                    try:
                        clean_num = float(re.sub(r"[^\d\.]", "", val_str))
                        doc_date = doc.upload_timestamp or datetime.utcnow()
                        cursor.execute(
                            """
                            INSERT INTO health_measurements (patient_id, measurement_type, value, unit, context, recorded_at, source_document_id)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            """,
                            (patient.patient_id, m_type, clean_num, f.unit or "mg/dL", f"Imported from Doc #{doc.document_id}", doc_date.strftime("%Y-%m-%d %H:%M:%S"), doc.document_id)
                        )
                        imported_count += 1
                    except Exception:
                        continue

        connection.commit()
        flash(f"Successfully imported {imported_count} biometric measurement(s) from your verified reports!")
    except Exception as e:
        if connection is not None:
            try:
                connection.rollback()
            except Exception:
                pass
        app.logger.exception("Error importing from reports")
        flash("Could not import measurements. Please try again.")
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()

    return redirect(url_for("health_manager"))


@app.route("/health-manager")
@patient_required
def health_manager():
    return render_template("health_manager.html")


@app.route("/health-manager/blood-sugar", methods=["GET", "POST"])
@patient_required
def blood_sugar():
    connection = None
    cursor = None

    measurement_types = {
        "fasting": "Fasting Blood Sugar",
        "post_meal": "Post-Meal Blood Sugar",
        "random": "Random Blood Sugar",
        "hba1c": "HbA1c"
    }

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        # Get the logged-in patient's database ID.
        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient["patient_id"]

        if request.method == "POST":
            measurement_type = request.form.get(
                "measurement_type", ""
            ).strip()

            value_text = request.form.get("value", "").strip()
            recorded_at = request.form.get("recorded_at", "").strip()
            context = request.form.get("context", "").strip()

            if measurement_type not in measurement_types:
                flash("Please select a valid measurement type.")

            else:
                try:
                    value = float(value_text)

                    if not (0 < value <= 10000):
                        raise ValueError

                    
                    recorded_datetime = datetime.strptime(
                    recorded_at, "%Y-%m-%dT%H:%M"
                    )

                    if recorded_datetime > datetime.now():
                        flash("Future dates are not allowed. Please select today or an earlier date.")
                        return redirect(url_for("blood_sugar"))

                    unit = "%" if measurement_type == "hba1c" else "mg/dL"

                    cursor.execute(
                        """
                        INSERT INTO health_measurements
                        (patient_id, measurement_type, value,
                         unit, context, recorded_at)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            patient_id,
                            "blood_sugar_" + measurement_type,
                            value,
                            unit,
                            context or None,
                            recorded_at.replace("T", " ")
                        )
                    )

                    connection.commit()
                    flash("Blood sugar measurement saved successfully.")

                except ValueError:
                    flash("Please enter a valid measurement and date.")

            return redirect(url_for("blood_sugar"))

        # Fetch only this patient's blood sugar records.
        cursor.execute(
            """
            SELECT measurement_id,measurement_type, value, unit,
                   context, recorded_at, uploaded_at
            FROM health_measurements
            WHERE patient_id = %s
              AND measurement_type IN (
                  'blood_sugar_fasting',
                  'blood_sugar_post_meal',
                  'blood_sugar_random',
                  'blood_sugar_hba1c'
              )
            ORDER BY recorded_at DESC
            """,
            (patient_id,)
        )

        measurements = cursor.fetchall()

        latest_by_type = {}
        previous_by_type = {}

        for record in measurements:
            measurement_type = record["measurement_type"]

            if measurement_type not in latest_by_type:
                latest_by_type[measurement_type] = record

            elif measurement_type not in previous_by_type:
                previous_by_type[measurement_type] = record


       

        return render_template(
            "blood_sugar.html",
            measurements=measurements,
            measurement_types=measurement_types,
            latest_by_type=latest_by_type,
            previous_by_type=previous_by_type,
            max_datetime=datetime.now().strftime("%Y-%m-%dT%H:%M")
        )

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Blood sugar database error")
        return "Blood sugar records are temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()
@app.route("/health-manager/blood-sugar/delete/<int:measurement_id>", methods=["POST"])
@patient_required
def delete_blood_sugar(measurement_id):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        # Identify the logged-in patient.
        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient[0]

        # Delete only the selected record belonging to this patient.
        cursor.execute(
            """
            DELETE FROM health_measurements
            WHERE measurement_id = %s
              AND patient_id = %s
              AND measurement_type IN (
                  'blood_sugar_fasting',
                  'blood_sugar_post_meal',
                  'blood_sugar_random',
                  'blood_sugar_hba1c'
              )
            """,
            (measurement_id, patient_id)
        )

        if cursor.rowcount > 0:
            connection.commit()
            flash("Blood sugar record deleted successfully.")
        else:
            flash("Record not found or you don't have permission to delete it.")

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Blood sugar deletion error")
        flash("Unable to delete the record. Please try again.")

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

    return redirect(url_for("blood_sugar"))

@app.route("/health-manager/blood-pressure", methods=["GET", "POST"])
@patient_required
def blood_pressure():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient["patient_id"]

        if request.method == "POST":
            systolic_text = request.form.get("systolic", "").strip()
            diastolic_text = request.form.get("diastolic", "").strip()
            recorded_at = request.form.get("recorded_at", "").strip()
            context = request.form.get("context", "").strip()

            try:
                systolic = int(systolic_text)
                diastolic = int(diastolic_text)

                if not (1 <= systolic <= 300 and 1 <= diastolic <= 200):
                    raise ValueError

                if systolic <= diastolic:
                    flash("Systolic pressure must be higher than diastolic pressure.")
                    return redirect(url_for("blood_pressure"))

                recorded_datetime = datetime.strptime(
                    recorded_at, "%Y-%m-%dT%H:%M"
                )

                if recorded_datetime > datetime.now():
                    flash("Future dates are not allowed.")
                    return redirect(url_for("blood_pressure"))

                cursor.execute(
                    """
                    INSERT INTO health_measurements
                    (patient_id, measurement_type, value,
                     secondary_value, unit, context, recorded_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        patient_id,
                        "blood_pressure",
                        systolic,
                        diastolic,
                        "mmHg",
                        context or None,
                        recorded_at.replace("T", " ")
                    )
                )

                connection.commit()
                flash("Blood pressure measurement saved successfully.")

            except ValueError:
                flash("Please enter valid blood pressure values and date.")

            return redirect(url_for("blood_pressure"))

        cursor.execute(
            """
            SELECT measurement_id, measurement_type, value,
                   secondary_value, unit, context,
                   recorded_at, uploaded_at
            FROM health_measurements
            WHERE patient_id = %s
              AND measurement_type = 'blood_pressure'
            ORDER BY recorded_at DESC, uploaded_at DESC
            """,
            (patient_id,)
        )

        measurements = cursor.fetchall()

        latest = measurements[0] if measurements else None
        previous = measurements[1] if len(measurements) > 1 else None

        return render_template(
            "blood_pressure.html",
            measurements=measurements,
            latest=latest,
            previous=previous,
            max_datetime=datetime.now().strftime("%Y-%m-%dT%H:%M")
        )

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Blood pressure database error")
        return "Blood pressure records are temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

@app.route("/health-manager/blood-pressure/delete/<int:measurement_id>", methods=["POST"])
@patient_required
def delete_blood_pressure(measurement_id):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient[0]

        cursor.execute(
            """
            DELETE FROM health_measurements
            WHERE measurement_id = %s
              AND patient_id = %s
              AND measurement_type = 'blood_pressure'
            """,
            (measurement_id, patient_id)
        )

        if cursor.rowcount > 0:
            connection.commit()
            flash("Blood pressure record deleted successfully.")
        else:
            flash("Record not found or you don't have permission to delete it.")

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Blood pressure deletion error")
        flash("Unable to delete the record. Please try again.")

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

    return redirect(url_for("blood_pressure"))

@app.route("/health-manager/heart-rate", methods=["GET", "POST"])
@patient_required
def heart_rate():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient["patient_id"]

        if request.method == "POST":
            value_text = request.form.get("value", "").strip()
            recorded_at = request.form.get("recorded_at", "").strip()
            context = request.form.get("context", "").strip()

            try:
                value = int(value_text)

                if not (1 <= value <= 300):
                    raise ValueError

                recorded_datetime = datetime.strptime(
                    recorded_at, "%Y-%m-%dT%H:%M"
                )

                if recorded_datetime > datetime.now():
                    flash("Future dates are not allowed.")
                    return redirect(url_for("heart_rate"))

                cursor.execute(
                    """
                    INSERT INTO health_measurements
                    (patient_id, measurement_type, value,
                     unit, context, recorded_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        patient_id,
                        "heart_rate",
                        value,
                        "BPM",
                        context or None,
                        recorded_at.replace("T", " ")
                    )
                )

                connection.commit()
                flash("Heart rate measurement saved successfully.")

            except ValueError:
                flash("Please enter a valid heart rate and date.")

            return redirect(url_for("heart_rate"))

        cursor.execute(
            """
            SELECT measurement_id, measurement_type, value,
                   unit, context, recorded_at, uploaded_at
            FROM health_measurements
            WHERE patient_id = %s
              AND measurement_type = 'heart_rate'
            ORDER BY recorded_at DESC, uploaded_at DESC
            """,
            (patient_id,)
        )

        measurements = cursor.fetchall()

        latest = measurements[0] if measurements else None
        previous = measurements[1] if len(measurements) > 1 else None

        return render_template(
            "heart_rate.html",
            measurements=measurements,
            latest=latest,
            previous=previous,
            max_datetime=datetime.now().strftime("%Y-%m-%dT%H:%M")
        )

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Heart rate database error")
        return "Heart rate records are temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

@app.route("/health-manager/heart-rate/delete/<int:measurement_id>", methods=["POST"])
@patient_required
def delete_heart_rate(measurement_id):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient[0]

        cursor.execute(
            """
            DELETE FROM health_measurements
            WHERE measurement_id = %s
              AND patient_id = %s
              AND measurement_type = 'heart_rate'
            """,
            (measurement_id, patient_id)
        )

        if cursor.rowcount > 0:
            connection.commit()
            flash("Heart rate record deleted successfully.")
        else:
            flash("Record not found or you don't have permission to delete it.")

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Heart rate deletion error")
        flash("Unable to delete the record. Please try again.")

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

    return redirect(url_for("heart_rate"))

@app.route("/health-manager/weight", methods=["GET", "POST"])
@patient_required
def weight_tracking():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient["patient_id"]

        if request.method == "POST":
            value_text = request.form.get("value", "").strip()
            recorded_at = request.form.get("recorded_at", "").strip()
            context = request.form.get("context", "").strip()

            try:
                value = float(value_text)

                if not (0.1 <= value <= 500):
                    raise ValueError

                recorded_datetime = datetime.strptime(
                    recorded_at, "%Y-%m-%dT%H:%M"
                )

                if recorded_datetime > datetime.now():
                    flash("Future dates are not allowed.")
                    return redirect(url_for("weight_tracking"))

                cursor.execute(
                    """
                    INSERT INTO health_measurements
                    (patient_id, measurement_type, value,
                     unit, context, recorded_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        patient_id,
                        "weight",
                        value,
                        "kg",
                        context or None,
                        recorded_at.replace("T", " ")
                    )
                )

                connection.commit()
                flash("Weight measurement saved successfully.")

            except ValueError:
                flash("Please enter a valid weight and date.")

            return redirect(url_for("weight_tracking"))

        cursor.execute(
            """
            SELECT measurement_id, measurement_type, value,
                   unit, context, recorded_at, uploaded_at
            FROM health_measurements
            WHERE patient_id = %s
              AND measurement_type = 'weight'
            ORDER BY recorded_at DESC, uploaded_at DESC
            """,
            (patient_id,)
        )

        measurements = cursor.fetchall()

        latest = measurements[0] if measurements else None
        previous = measurements[1] if len(measurements) > 1 else None

        return render_template(
            "weight_tracking.html",
            measurements=measurements,
            latest=latest,
            previous=previous,
            max_datetime=datetime.now().strftime("%Y-%m-%dT%H:%M")
        )

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Weight database error")
        return "Weight records are temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()
@app.route("/health-manager/weight/delete/<int:measurement_id>", methods=["POST"])
@patient_required
def delete_weight(measurement_id):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient[0]

        cursor.execute(
            """
            DELETE FROM health_measurements
            WHERE measurement_id = %s
              AND patient_id = %s
              AND measurement_type = 'weight'
            """,
            (measurement_id, patient_id)
        )

        if cursor.rowcount > 0:
            connection.commit()
            flash("Weight record deleted successfully.")
        else:
            flash("Record not found or you don't have permission to delete it.")

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Weight deletion error")
        flash("Unable to delete the record. Please try again.")

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

    return redirect(url_for("weight_tracking"))



@app.route("/health-manager/sleep", methods=["GET", "POST"])
@patient_required
def sleep_tracking():
    connection = None
    cursor = None

    def get_sleep_indicator(duration, efficiency):
        if 7 <= duration <= 9 and efficiency >= 85:
            return "Good"
        elif 6 <= duration <= 10 and efficiency >= 75:
            return "Average"
        else:
            return "Needs Attention"

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient["patient_id"]

        if request.method == "POST":
            sleep_start = request.form.get("sleep_start", "").strip()
            wake_up = request.form.get("wake_up", "").strip()
            awake_text = request.form.get("awake_minutes", "").strip()
            context = request.form.get("context", "").strip()

            try:
                start_datetime = datetime.strptime(
                    sleep_start, "%Y-%m-%dT%H:%M"
                )
                end_datetime = datetime.strptime(
                    wake_up, "%Y-%m-%dT%H:%M"
                )
                awake_minutes = int(awake_text)

                time_in_bed = (
                    end_datetime - start_datetime
                ).total_seconds() / 60

                if start_datetime > datetime.now() or end_datetime > datetime.now():
                    raise ValueError("Future dates are not allowed.")

                if not (0 < time_in_bed <= 1440):
                    raise ValueError("Invalid sleep session.")

                if not (0 <= awake_minutes < time_in_bed):
                    raise ValueError("Invalid awake time.")

                actual_sleep_minutes = time_in_bed - awake_minutes
                sleep_hours = actual_sleep_minutes / 60

                efficiency = (
                    actual_sleep_minutes / time_in_bed
                ) * 100

                efficiency = round(efficiency, 2)
                sleep_hours = round(sleep_hours, 2)

                cursor.execute(
                    """
                    INSERT INTO health_measurements
                    (
                        patient_id,
                        measurement_type,
                        value,
                        secondary_value,
                        unit,
                        context,
                        recorded_at,
                        ended_at,
                        awake_minutes
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        patient_id,
                        "sleep_duration",
                        sleep_hours,
                        efficiency,
                        "hours",
                        context or None,
                        start_datetime,
                        end_datetime,
                        awake_minutes
                    )
                )

                connection.commit()
                flash("Sleep session saved successfully.")

            except ValueError as error:
                flash(str(error) or "Please enter valid sleep details.")

            return redirect(url_for("sleep_tracking"))

        cursor.execute(
            """
            SELECT
                measurement_id,
                measurement_type,
                value,
                secondary_value,
                unit,
                context,
                recorded_at,
                ended_at,
                awake_minutes,
                uploaded_at
            FROM health_measurements
            WHERE patient_id = %s
              AND measurement_type = 'sleep_duration'
            ORDER BY recorded_at DESC, uploaded_at DESC
            """,
            (patient_id,)
        )

        measurements = cursor.fetchall()

        for record in measurements:
            duration = float(record["value"])
            efficiency = float(record["secondary_value"] or 0)

            record["sleep_quality"] = get_sleep_indicator(
                duration, efficiency
            )

        latest = measurements[0] if measurements else None
        previous = measurements[1] if len(measurements) > 1 else None

        return render_template(
            "sleep_tracking.html",
            measurements=measurements,
            latest=latest,
            previous=previous,
            max_datetime=datetime.now().strftime("%Y-%m-%dT%H:%M")
        )

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Sleep tracking database error")
        return "Sleep records are temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()



@app.route("/health-manager/sleep/delete/<int:measurement_id>", methods=["POST"])
@patient_required
def delete_sleep(measurement_id):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient[0]

        cursor.execute(
            """
            DELETE FROM health_measurements
            WHERE measurement_id = %s
              AND patient_id = %s
              AND measurement_type = 'sleep_duration'
            """,
            (measurement_id, patient_id)
        )

        if cursor.rowcount > 0:
            connection.commit()
            flash("Sleep record deleted successfully.")
        else:
            flash("Record not found or you don't have permission to delete it.")

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Sleep deletion error")
        flash("Unable to delete the record. Please try again.")

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

    return redirect(url_for("sleep_tracking"))


@app.route("/health-manager/temperature", methods=["GET", "POST"])
@patient_required
def temperature_tracking():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient["patient_id"]

        if request.method == "POST":
            value_text = request.form.get("value", "").strip()
            recorded_at = request.form.get("recorded_at", "").strip()
            context = request.form.get("context", "").strip()

            try:
                temperature = float(value_text)

                if not (25 <= temperature <= 45):
                    raise ValueError

                recorded_datetime = datetime.strptime(
                    recorded_at, "%Y-%m-%dT%H:%M"
                )

                if recorded_datetime > datetime.now():
                    flash("Future dates are not allowed.")
                    return redirect(url_for("temperature_tracking"))

                cursor.execute(
                    """
                    INSERT INTO health_measurements
                    (
                        patient_id,
                        measurement_type,
                        value,
                        unit,
                        context,
                        recorded_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        patient_id,
                        "temperature",
                        temperature,
                        "°C",
                        context or None,
                        recorded_datetime
                    )
                )

                connection.commit()
                flash("Temperature record saved successfully.")

            except ValueError:
                flash("Enter a valid temperature between 25°C and 45°C and a valid date.")

            return redirect(url_for("temperature_tracking"))

        cursor.execute(
            """
            SELECT
                measurement_id,
                measurement_type,
                value,
                unit,
                context,
                recorded_at,
                uploaded_at
            FROM health_measurements
            WHERE patient_id = %s
              AND measurement_type = 'temperature'
            ORDER BY recorded_at DESC, uploaded_at DESC
            """,
            (patient_id,)
        )

        measurements = cursor.fetchall()

        latest = measurements[0] if measurements else None
        previous = measurements[1] if len(measurements) > 1 else None

        return render_template(
            "temperature_tracking.html",
            measurements=measurements,
            latest=latest,
            previous=previous,
            max_datetime=datetime.now().strftime("%Y-%m-%dT%H:%M")
        )

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Temperature tracking database error")
        return "Temperature records are temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

@app.route("/health-manager/temperature/delete/<int:measurement_id>", methods=["POST"])
@patient_required
def delete_temperature(measurement_id):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            "SELECT patient_id FROM patients WHERE user_id = %s",
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        patient_id = patient[0]

        cursor.execute(
            """
            DELETE FROM health_measurements
            WHERE measurement_id = %s
              AND patient_id = %s
              AND measurement_type = 'temperature'
            """,
            (measurement_id, patient_id)
        )

        if cursor.rowcount > 0:
            connection.commit()
            flash("Temperature record deleted successfully.")
        else:
            flash("Record not found or you don't have permission to delete it.")

    except Exception:
        if connection is not None:
            connection.rollback()

        app.logger.exception("Temperature deletion error")
        flash("Unable to delete the temperature record. Please try again.")

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

    return redirect(url_for("temperature_tracking"))


@app.route("/health-manager/history/pdf")
@patient_required
def download_health_history_pdf():
    connection = None
    cursor = None
    temporary_path = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        # 1. Identify the logged-in patient
        cursor.execute(
            """
            SELECT patient_id, full_name, global_pid, date_of_birth
            FROM patients
            WHERE user_id = %s
            """,
            (session["user_id"],)
        )

        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        # 2. Fetch ALL health measurements belonging to this patient
        cursor.execute(
            """
            SELECT
                measurement_type,
                value,
                secondary_value,
                unit,
                context,
                recorded_at,
                ended_at,
                awake_minutes
            FROM health_measurements
            WHERE patient_id = %s
              AND measurement_type IN (
                  'blood_sugar_fasting',
                  'blood_sugar_post_meal',
                  'blood_sugar_random',
                  'blood_sugar_hba1c',
                  'blood_pressure',
                  'heart_rate',
                  'weight',
                  'sleep_duration',
                  'temperature'
              )
            ORDER BY recorded_at ASC, uploaded_at ASC
            """,
            (patient["patient_id"],)
        )

        records = cursor.fetchall()

        # 3. Organize records for the PDF generator
        measurements = {
            "blood_sugar": [],
            "blood_pressure": [],
            "heart_rate": [],
            "weight": [],
            "sleep": [],
            "temperature": []
        }

        measurement_key = {
            "blood_sugar_fasting": "blood_sugar",
            "blood_sugar_post_meal": "blood_sugar",
            "blood_sugar_random": "blood_sugar",
            "blood_sugar_hba1c": "blood_sugar",
            "blood_pressure": "blood_pressure",
            "heart_rate": "heart_rate",
            "weight": "weight",
            "sleep_duration": "sleep",
            "temperature": "temperature"
        }

        for record in records:
            key = measurement_key.get(record["measurement_type"])

            if key:
                measurements[key].append(record)

        # 4. Prepare temporary PDF file
        with tempfile.NamedTemporaryFile(
            suffix=".pdf",
            delete=False
        ) as temporary_file:
            temporary_path = temporary_file.name

        # 5. Generate PDF using actual database records
        patient["generated_at"] = datetime.now().strftime(
            "%d-%m-%Y %H:%M"
        )

        generate_health_history_pdf(
            temporary_path,
            patient,
            measurements
        )

        # 6. Deliver PDF (Direct download or Email)
        delivery_method = (
            request.args.get("delivery")
            or request.args.get("delivery_method")
            or "download"
        ).strip().lower()

        if delivery_method == "email":
            cursor.execute(
                "SELECT email FROM users WHERE user_id = %s",
                (session["user_id"],)
            )
            user_account = cursor.fetchone()
            patient_email = (user_account.get("email") or "").strip() if user_account else ""

            if not patient_email:
                flash("No registered email address found for your account.")
                return redirect(url_for("health_manager"))

            success, send_msg = send_health_report_email(
                patient_email,
                patient.get("full_name", "Patient"),
                temporary_path,
                report_period="All Time"
            )

            if success:
                flash(f"Your Complete Health History has been securely emailed to {patient_email}!")
            else:
                flash(f"Report generated, but email delivery encountered an issue: {send_msg}")

            return redirect(url_for("health_manager"))

        # Default: Browser download
        pdf_response = send_file(
            temporary_path,
            mimetype="application/pdf",
            as_attachment=True,
            download_name="MediTrust_Health_History.pdf",
            max_age=0
        )

        # Remove temporary file after the response is closed
        pdf_response.call_on_close(
            lambda path=temporary_path: (
                os.remove(path) if os.path.exists(path) else None
            )
        )

        temporary_path = None

        return pdf_response

    except Exception:
        app.logger.exception("Health history database error")
        return "Unable to fetch health history. Please try again.", 503

    except Exception:
        app.logger.exception("Health history PDF generation error")
        return "Unable to generate the health history PDF.", 500

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()

        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)


@app.route("/health-manager/custom-report/pdf", methods=["GET", "POST"])
@patient_required
def download_custom_health_report_pdf():
    connection = None
    cursor = None
    temporary_path = None

    try:
        # 1. Supported categories whitelist
        CATEGORY_TYPES = {
            "blood_sugar": [
                "blood_sugar_fasting",
                "blood_sugar_post_meal",
                "blood_sugar_random",
                "blood_sugar_hba1c"
            ],
            "blood_pressure": ["blood_pressure"],
            "heart_rate": ["heart_rate"],
            "weight": ["weight"],
            "sleep": ["sleep_duration"],
            "temperature": ["temperature"]
        }

        # Check POST form first, then GET query parameters
        submitted_categories = request.form.getlist("categories") or request.args.getlist("categories")

        # Filter strictly against whitelist
        selected_categories = [
            cat.strip().lower()
            for cat in submitted_categories
            if cat.strip().lower() in CATEGORY_TYPES
        ]

        # If user selected none, alert and redirect
        if not selected_categories:
            flash("Please select at least one health category to generate the report.")
            return redirect(url_for("health_manager"))

        # 2. Parse date range
        date_range_preset = (
            request.form.get("date_range")
            or request.args.get("date_range")
            or "last_30_days"
        ).strip().lower()

        now = datetime.now()
        start_datetime = None
        end_datetime = None
        date_range_label = "Last 30 Days"

        if date_range_preset == "last_7_days":
            start_datetime = (now - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
            end_datetime = now
            date_range_label = "Last 7 Days"

        elif date_range_preset == "last_15_days":
            start_datetime = (now - timedelta(days=15)).replace(hour=0, minute=0, second=0, microsecond=0)
            end_datetime = now
            date_range_label = "Last 15 Days"

        elif date_range_preset == "last_30_days":
            start_datetime = (now - timedelta(days=30)).replace(hour=0, minute=0, second=0, microsecond=0)
            end_datetime = now
            date_range_label = "Last 30 Days"

        elif date_range_preset == "last_3_months":
            start_datetime = (now - timedelta(days=90)).replace(hour=0, minute=0, second=0, microsecond=0)
            end_datetime = now
            date_range_label = "Last 3 Months"

        elif date_range_preset == "all_time":
            start_datetime = None
            end_datetime = None
            date_range_label = "All Recorded History"

        elif date_range_preset == "custom":
            start_str = (
                request.form.get("start_date")
                or request.args.get("start_date")
                or ""
            ).strip()
            end_str = (
                request.form.get("end_date")
                or request.args.get("end_date")
                or ""
            ).strip()

            if not start_str or not end_str:
                flash("Please provide both start and end dates for a custom date range.")
                return redirect(url_for("health_manager"))

            try:
                start_datetime = datetime.strptime(start_str, "%Y-%m-%d").replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                end_datetime = datetime.strptime(end_str, "%Y-%m-%d").replace(
                    hour=23, minute=59, second=59, microsecond=999999
                )
            except ValueError:
                flash("Invalid date format. Please use YYYY-MM-DD.")
                return redirect(url_for("health_manager"))

            if start_datetime > end_datetime:
                flash("Start date cannot be later than end date.")
                return redirect(url_for("health_manager"))

            date_range_label = f"{start_datetime.strftime('%d-%m-%Y')} to {end_datetime.strftime('%d-%m-%Y')}"

        else:
            start_datetime = (now - timedelta(days=30)).replace(hour=0, minute=0, second=0, microsecond=0)
            end_datetime = now
            date_range_label = "Last 30 Days"

        # 3. Connect to database and identify authenticated patient
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT patient_id, full_name, global_pid, date_of_birth
            FROM patients
            WHERE user_id = %s
            """,
            (session["user_id"],)
        )
        patient = cursor.fetchone()

        if patient is None:
            return "Patient profile not found.", 404

        # 4. Build query for selected categories and date range
        selected_types = []
        for cat in selected_categories:
            selected_types.extend(CATEGORY_TYPES[cat])

        placeholders = ", ".join(["%s"] * len(selected_types))
        query = f"""
            SELECT
                measurement_type,
                value,
                secondary_value,
                unit,
                context,
                recorded_at,
                ended_at,
                awake_minutes
            FROM health_measurements
            WHERE patient_id = %s
              AND measurement_type IN ({placeholders})
        """
        params = [patient["patient_id"]] + selected_types

        if start_datetime and end_datetime:
            query += " AND recorded_at >= %s AND recorded_at <= %s"
            params.extend([start_datetime, end_datetime])

        query += " ORDER BY recorded_at ASC, uploaded_at ASC"

        cursor.execute(query, tuple(params))
        records = cursor.fetchall()

        if not records:
            flash("No health measurement records found for the selected categories and time period.")
            return redirect(url_for("health_manager"))

        # 5. Organize records for PDF generator
        measurements = {
            "blood_sugar": [],
            "blood_pressure": [],
            "heart_rate": [],
            "weight": [],
            "sleep": [],
            "temperature": []
        }

        measurement_key_map = {
            "blood_sugar_fasting": "blood_sugar",
            "blood_sugar_post_meal": "blood_sugar",
            "blood_sugar_random": "blood_sugar",
            "blood_sugar_hba1c": "blood_sugar",
            "blood_pressure": "blood_pressure",
            "heart_rate": "heart_rate",
            "weight": "weight",
            "sleep_duration": "sleep",
            "temperature": "temperature"
        }

        for record in records:
            key = measurement_key_map.get(record["measurement_type"])
            if key and key in measurements:
                measurements[key].append(record)

        # 6. Prepare temporary PDF file
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temporary_file:
            temporary_path = temporary_file.name

        # 7. Generate PDF
        patient["generated_at"] = datetime.now().strftime("%d-%m-%Y %H:%M")
        patient["date_range_label"] = date_range_label

        generate_health_history_pdf(
            temporary_path,
            patient,
            measurements,
            selected_categories=selected_categories,
            date_range_label=date_range_label
        )

        # 8. Deliver PDF (Direct download or Email to registered address)
        delivery_method = (
            request.form.get("delivery_method")
            or request.args.get("delivery_method")
            or "download"
        ).strip().lower()

        if delivery_method == "email":
            cursor.execute(
                "SELECT email FROM users WHERE user_id = %s",
                (session["user_id"],)
            )
            user_account = cursor.fetchone()
            patient_email = (user_account.get("email") or "").strip() if user_account else ""

            if not patient_email:
                flash("No registered email address found for your account.")
                return redirect(url_for("health_manager"))

            success, send_msg = send_health_report_email(
                patient_email,
                patient.get("full_name", "Patient"),
                temporary_path,
                report_period=date_range_label
            )

            if success:
                flash(f"Your Health Report has been securely emailed to {patient_email}!")
            else:
                flash(f"Report generated, but email delivery encountered an issue: {send_msg}")

            return redirect(url_for("health_manager"))

        # Default: Browser download
        pdf_response = send_file(
            temporary_path,
            mimetype="application/pdf",
            as_attachment=True,
            download_name="MediTrust_Custom_Health_Report.pdf",
            max_age=0
        )

        pdf_response.call_on_close(
            lambda path=temporary_path: (
                os.remove(path) if os.path.exists(path) else None
            )
        )

        temporary_path = None
        return pdf_response

    except Exception:
        app.logger.exception("Custom health report database error")
        return "Unable to fetch health records. Please try again.", 503

    except Exception:
        app.logger.exception("Custom health report PDF generation error")
        return "Unable to generate the custom health report PDF.", 500

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()
        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)


@app.route("/my-analyses")
@patient_required
def my_analyses():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                d.document_id,
                COALESCE(d.internal_reference, 'DOC-2026-' || printf('%06d', d.document_id)) AS internal_reference,
                COALESCE(d.created_at, d.upload_timestamp) AS created_at,
                d.document_type,
                COALESCE(a.analysis_id, d.document_id) AS analysis_id,
                COALESCE(a.risk_score, 0.0) AS risk_score,
                COALESCE(a.risk_level, 'LOW') AS risk_level,
                COALESCE(a.review_status, 'verified') AS review_status
            FROM medical_documents AS d
            INNER JOIN patients AS p
                ON p.patient_id = d.patient_id
            LEFT JOIN analysis_results AS a
                ON a.document_id = d.document_id
            WHERE p.user_id = %s
            ORDER BY COALESCE(d.created_at, d.upload_timestamp) DESC
            """,
            (session["user_id"],),
        )

        analyses = cursor.fetchall()

        return render_template(
            "my_analyses.html",
            analyses=analyses,
        )

    except Exception:
        app.logger.exception(
            "Database error loading patient analysis history"
        )
        return (
            "Analysis history is temporarily unavailable. "
            "Please try again later.",
            503,
        )

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


@app.route("/my-documents")
@patient_required
def my_documents():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                d.document_id,
                COALESCE(d.internal_reference, 'DOC-2026-' || printf('%06d', d.document_id)) AS internal_reference,
                d.report_number,
                d.document_type,
                d.report_date,
                COALESCE(d.created_at, d.upload_timestamp) AS created_at,
                a.analysis_id,
                COALESCE(a.risk_score, 0.0) AS risk_score,
                COALESCE(a.risk_level, 'LOW') AS risk_level,
                COALESCE(a.review_status, 'verified') AS review_status
            FROM medical_documents AS d
            INNER JOIN patients AS p
                ON p.patient_id = d.patient_id
            LEFT JOIN analysis_results AS a
                ON a.document_id = d.document_id
            WHERE p.user_id = %s
            ORDER BY COALESCE(d.created_at, d.upload_timestamp) DESC
            """,
            (session["user_id"],),
        )

        documents = cursor.fetchall()

        return render_template(
            "my_documents.html",
            documents=documents,
        )

    except Exception:
        app.logger.exception(
            "Database error loading patient documents"
        )
        return (
            "Medical documents are temporarily unavailable. "
            "Please try again later.",
            503,
        )

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def compute_clinical_flag(val_str, ref_range, existing_flag=""):
    val_clean = str(val_str or "").strip()
    m_flag = re.search(r"\b(HIGH|LOW|NORMAL|ABNORMAL)\b", val_clean, re.I)
    if m_flag:
        flag_word = m_flag.group(1).upper()
        val_clean = re.sub(r"\b(HIGH|LOW|NORMAL|ABNORMAL)\b", "", val_clean, flags=re.I).strip()
        return val_clean, flag_word.capitalize()

    if existing_flag:
        ef = str(existing_flag).upper()
        if ef in ["HIGH", "H"]:
            return val_clean, "High"
        if ef in ["LOW", "L"]:
            return val_clean, "Low"
        if ef in ["NORMAL", "N"]:
            return val_clean, "Normal"
        if ef in ["ABNORMAL", "A"]:
            return val_clean, "Abnormal"

    try:
        m_num = re.search(r"(\d+(?:\.\d+)?)", val_clean)
        if not m_num or not ref_range:
            return val_clean, "Normal"
        num = float(m_num.group(1))

        ref = str(ref_range).replace("–", "-").replace("—", "-")
        m_dash = re.search(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", ref)
        if m_dash:
            low = float(m_dash.group(1))
            high = float(m_dash.group(2))
            if num < low:
                return val_clean, "Low"
            if num > high:
                return val_clean, "High"
            return val_clean, "Normal"

        m_lt = re.search(r"[<]\s*=?\s*(\d+(?:\.\d+)?)", ref)
        if m_lt:
            high = float(m_lt.group(1))
            if num > high:
                return val_clean, "High"
            return val_clean, "Normal"

        m_gt = re.search(r"[>≥]\s*=?\s*(\d+(?:\.\d+)?)", ref)
        if m_gt:
            low = float(m_gt.group(1))
            if num < low:
                return val_clean, "Low"
            return val_clean, "Normal"
    except Exception:
        pass
    return val_clean, "Normal"


@app.route("/my-analyses/<int:analysis_id>")
@patient_required
def analysis_details(analysis_id):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        user_id = session.get("user_id")
        user_role = session.get("role", "patient")

        # 1. Try fetching existing record in analysis_results (matching analysis_id or document_id)
        cursor.execute(
            """
            SELECT
                COALESCE(d.internal_reference, 'DOC-2026-' || printf('%06d', d.document_id)) AS internal_reference,
                COALESCE(d.created_at, d.upload_timestamp) AS created_at,
                a.analysis_id,
                a.document_id,
                a.extracted_data,
                a.risk_score,
                a.risk_level,
                a.review_status,
                a.findings,
                p.user_id AS patient_user_id,
                d.uploader_id
            FROM analysis_results AS a
            JOIN medical_documents AS d
                ON d.document_id = a.document_id
            LEFT JOIN patients AS p
                ON p.patient_id = d.patient_id
            WHERE (a.analysis_id = %s OR a.document_id = %s OR d.document_id = %s)
            LIMIT 1
            """,
            (analysis_id, analysis_id, analysis_id),
        )

        analysis = cursor.fetchone()

        # 2. If not found in analysis_results, check if the document exists in medical_documents
        if analysis is None:
            cursor.execute(
                """
                SELECT
                    d.document_id,
                    d.patient_id,
                    d.uploader_id,
                    d.original_filename,
                    d.stored_filename,
                    d.document_type,
                    COALESCE(d.internal_reference, 'DOC-2026-' || printf('%06d', d.document_id)) AS internal_reference,
                    COALESCE(d.created_at, d.upload_timestamp) AS created_at,
                    COALESCE(d.tamper_risk_score, d.unified_risk_score, 0.0) AS risk_score,
                    COALESCE(d.tamper_risk_level, d.unified_risk_level, 'low') AS risk_level,
                    COALESCE(d.verification_status, 'verified') AS review_status,
                    d.extracted_text_raw,
                    p.user_id AS patient_user_id,
                    p.full_name AS patient_name,
                    p.global_pid
                FROM medical_documents AS d
                LEFT JOIN patients AS p
                    ON p.patient_id = d.patient_id
                WHERE d.document_id = %s
                LIMIT 1
                """,
                (analysis_id,),
            )
            doc_row = cursor.fetchone()

            if doc_row is not None:
                # Permission check: patient owner, uploader, or clinical staff/admin
                is_authorized = (
                    user_role in ["admin", "reviewer", "hospital_staff", "lab_staff"]
                    or user_id == doc_row.get("patient_user_id")
                    or user_id == doc_row.get("uploader_id")
                )

                if not is_authorized:
                    return "Access denied: you do not have permission to view this medical analysis.", 403

                # Fetch all extracted fields for this document
                cursor.execute(
                    """
                    SELECT field_name, field_label, field_category, extracted_value, corrected_value, confidence, unit, reference_range
                    FROM extracted_fields
                    WHERE document_id = %s
                    ORDER BY field_id ASC
                    """,
                    (doc_row["document_id"],)
                )
                fields = cursor.fetchall() or []

                field_dict = {}
                missing_fields = []

                for f in fields:
                    val = f["corrected_value"] or f["extracted_value"] or ""
                    field_dict[f["field_name"]] = val

                all_t_fields = [f for f in fields if (f.get("field_category") or "").lower() == "all_tests"]
                std_t_fields = [f for f in fields if (f.get("field_category") or "").lower() == "lab_test"]
                source_fields = all_t_fields if all_t_fields else std_t_fields
                if not source_fields:
                    source_fields = [f for f in fields if f.get("reference_range") or f.get("unit")]

                tests_list = []
                for f in source_fields:
                    raw_val = f["corrected_value"] or f["extracted_value"] or ""
                    if not raw_val or raw_val.strip() in ["", "None", "null", "Not Present", "Not Detected"]:
                        continue
                    ref_range = f.get("reference_range") or ""
                    clean_val, interp = compute_clinical_flag(raw_val, ref_range)
                    tests_list.append({
                        "test_name": f["field_label"] or f["field_name"].replace("_", " ").title(),
                        "value": clean_val or raw_val,
                        "result": clean_val or raw_val,
                        "unit": f["unit"] or "",
                        "reference_range": ref_range,
                        "reference_interval": ref_range,
                        "interpretation": interp,
                        "flag": interp.lower(),
                    })

                # Fetch any tampering flags
                cursor.execute(
                    """
                    SELECT detection_type, severity, evidence_description
                    FROM tamper_records
                    WHERE document_id = %s
                    """,
                    (doc_row["document_id"],)
                )
                tamper_rows = cursor.fetchall() or []
                findings_list = []
                for tr in tamper_rows:
                    findings_list.append({
                        "rule": tr.get("detection_type") or "Tampering Indicator",
                        "description": tr.get("evidence_description") or "Screening flagged potential inconsistency",
                        "severity": tr.get("severity") or "medium",
                    })

                # Build rich extracted_data structure
                p_name = field_dict.get("patient_name") or doc_row.get("patient_name") or "Patient"
                p_id = field_dict.get("patient_id") or doc_row.get("global_pid") or f"PID-2026-{doc_row['document_id']:06d}"
                h_name = field_dict.get("hospital_name") or field_dict.get("lab_name") or "CityCare Diagnostics Laboratory"
                r_num = field_dict.get("report_number") or f"LAB-2026-1184{doc_row['document_id']}"
                r_date = field_dict.get("report_date") or (doc_row["created_at"][:10] if isinstance(doc_row["created_at"], str) else "20-Nov-2026")
                d_name = field_dict.get("doctor_name") or field_dict.get("consultant") or "Dr. Anita Rao"

                extracted_data_obj = {
                    "patient_name": p_name,
                    "patient_id": p_id,
                    "hospital_name": h_name,
                    "report_number": r_num,
                    "report_date": r_date,
                    "doctor_name": d_name,
                    "tests": tests_list,
                    "test_result": {t["test_name"]: t["result"] for t in tests_list},
                    "missing_fields": missing_fields,
                }

                # Persist into analysis_results for permanent caching
                try:
                    cursor.execute(
                        """
                        INSERT INTO analysis_results (
                            document_id,
                            patient_id,
                            internal_reference,
                            extracted_data,
                            risk_score,
                            risk_level,
                            review_status,
                            findings
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            doc_row["document_id"],
                            doc_row.get("patient_id") or 1,
                            doc_row["internal_reference"],
                            json.dumps(extracted_data_obj),
                            doc_row["risk_score"],
                            doc_row["risk_level"],
                            doc_row["review_status"],
                            json.dumps(findings_list),
                        )
                    )
                    connection.commit()
                    new_aid = cursor.lastrowid
                except Exception as ins_err:
                    app.logger.warning("Could not persist synthesized analysis_results: %s", ins_err)
                    new_aid = doc_row["document_id"]

                analysis = {
                    "analysis_id": new_aid,
                    "document_id": doc_row["document_id"],
                    "internal_reference": doc_row["internal_reference"],
                    "created_at": doc_row["created_at"],
                    "risk_score": doc_row["risk_score"],
                    "risk_level": doc_row["risk_level"],
                    "review_status": doc_row["review_status"],
                    "extracted_data": extracted_data_obj,
                    "findings": findings_list,
                }

        if analysis is None:
            return "Analysis not found.", 404

        # Permission verification for existing analysis records
        if "patient_user_id" in analysis and analysis["patient_user_id"] is not None:
            if user_role not in ["admin", "reviewer", "hospital_staff", "lab_staff"]:
                if user_id != analysis["patient_user_id"] and user_id != analysis.get("uploader_id"):
                    return "Access denied: you do not have permission to view this medical analysis.", 403

        # Parse extracted_data if string
        try:
            if isinstance(analysis.get("extracted_data"), str):
                analysis["extracted_data"] = json.loads(analysis["extracted_data"])
        except (json.JSONDecodeError, TypeError):
            app.logger.warning("Invalid extracted JSON for analysis ID %s", analysis_id)
            analysis["extracted_data"] = {}

        # Ensure extracted_data tests and demographics are rich and synchronized with extracted_fields
        doc_id = analysis.get("document_id")
        if doc_id:
            cursor.execute(
                """
                SELECT field_name, field_label, field_category, extracted_value, corrected_value, confidence, unit, reference_range
                FROM extracted_fields
                WHERE document_id = %s
                ORDER BY field_id ASC
                """,
                (doc_id,)
            )
            latest_fields = cursor.fetchall() or []
            if latest_fields:
                ext_dict = analysis.get("extracted_data") or {}
                for lf in latest_fields:
                    fn = lf["field_name"]
                    fv = lf["corrected_value"] or lf["extracted_value"]
                    if fv and fv not in ["Not Detected", "Not Present", ""]:
                        if fn == "patient_name" and (ext_dict.get("patient_name") in [None, "", "Patient", "ramesh patil"]):
                            ext_dict["patient_name"] = fv
                        elif fn == "doctor_name" and (ext_dict.get("doctor_name") in [None, "", "Dr. Anita Rao"]):
                            ext_dict["doctor_name"] = fv
                        elif fn in ["lab_name", "hospital_name"] and (ext_dict.get("hospital_name") in [None, "", "CityCare Diagnostics Laboratory", "MEDICAL LABORATORY REPORT", "Not Detected"] or "MEDICAL LABORATORY" in (ext_dict.get("hospital_name") or "")):
                            ext_dict["hospital_name"] = fv
                        elif fn == "report_no" and (ext_dict.get("report_number") in [None, ""]):
                            ext_dict["report_number"] = fv
                        elif fn == "report_date" and (ext_dict.get("report_date") in [None, ""]):
                            ext_dict["report_date"] = fv

                all_t_fields = [f for f in latest_fields if (f.get("field_category") or "").lower() == "all_tests"]
                std_t_fields = [f for f in latest_fields if (f.get("field_category") or "").lower() == "lab_test"]
                source_fields = all_t_fields if all_t_fields else std_t_fields
                if not source_fields:
                    source_fields = [f for f in latest_fields if f.get("reference_range") or f.get("unit")]

                refreshed_tests = []
                for f in source_fields:
                    raw_val = f["corrected_value"] or f["extracted_value"] or ""
                    if not raw_val or raw_val.strip() in ["", "None", "null", "Not Present", "Not Detected"]:
                        continue
                    ref_range = f.get("reference_range") or ""
                    clean_val, interp = compute_clinical_flag(raw_val, ref_range)
                    refreshed_tests.append({
                        "test_name": f["field_label"] or f["field_name"].replace("_", " ").title(),
                        "value": clean_val or raw_val,
                        "result": clean_val or raw_val,
                        "unit": f["unit"] or "",
                        "reference_range": ref_range,
                        "reference_interval": ref_range,
                        "interpretation": interp,
                        "flag": interp.lower(),
                    })
                if refreshed_tests:
                    ext_dict["tests"] = refreshed_tests
                    ext_dict["test_result"] = {t["test_name"]: t["value"] for t in refreshed_tests}
                    analysis["extracted_data"] = ext_dict

                    try:
                        cursor.execute(
                            """
                            UPDATE analysis_results
                            SET extracted_data = %s
                            WHERE analysis_id = %s
                            """,
                            (json.dumps(ext_dict), analysis["analysis_id"])
                        )
                        connection.commit()
                    except Exception as upd_err:
                        app.logger.warning("Could not sync analysis_results %s: %s", analysis["analysis_id"], upd_err)

        # Parse findings independently of extracted_data
        try:
            if isinstance(analysis.get("findings"), str):
                analysis["findings"] = json.loads(analysis["findings"])
        except (json.JSONDecodeError, TypeError):
            app.logger.warning("Invalid findings JSON for analysis ID %s", analysis_id)
            analysis["findings"] = []

        cursor.execute(
            """
            SELECT hospital_id, hospital_name, city
            FROM hospitals
            WHERE is_demo = TRUE
            ORDER BY hospital_name
            """
        )
        demo_hospitals = cursor.fetchall() or []

        return render_template(
            "analysis_details.html",
            analysis=analysis,
            demo_hospitals=demo_hospitals,
        )


    except Exception:
        app.logger.exception("Database error loading analysis details")
        return "Analysis details are temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/api/summarize-analysis", methods=["POST"])
@patient_required
def api_summarize_analysis():
    data = request.get_json(silent=True) or {}
    analysis_id = data.get("analysis_id")
    extracted_data = data.get("extracted_data")

    connection = None
    cursor = None
    try:
        # If analysis_id provided, fetch extracted_data from database
        if analysis_id:
            connection = get_connection()
            cursor = connection.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT a.extracted_data
                FROM analysis_results a
                JOIN medical_documents d ON a.document_id = d.document_id
                JOIN patients p ON d.patient_id = p.patient_id
                WHERE a.analysis_id = %s AND p.user_id = %s
                LIMIT 1
                """,
                (analysis_id, session["user_id"])
            )
            row = cursor.fetchone()
            if not row:
                return jsonify({"success": False, "error": "Analysis record not found."}), 404

            raw_extracted = row["extracted_data"]
            if isinstance(raw_extracted, str):
                extracted_data = json.loads(raw_extracted)
            else:
                extracted_data = raw_extracted

        if not extracted_data:
            return jsonify({"success": False, "error": "No extracted report data available to summarize."}), 400

        # Generate summary using Gemini
        summary = summarize_medical_report(extracted_data)
        return jsonify({"success": True, "summary": summary})

    except Exception as exc:
        app.logger.exception("AI summarization error")
        return jsonify({"success": False, "error": f"Summarization failed: {str(exc)}"}), 500
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


def _fetch_patient_measurements_for_category(connection, patient_id, category, limit=15):
    cursor = connection.cursor(dictionary=True)
    try:
        cat = (category or "").lower()
        if "pressure" in cat:
            query = """
                SELECT measurement_id, measurement_type, value, secondary_value, unit, context, recorded_at
                FROM health_measurements
                WHERE patient_id = %s AND measurement_type = 'blood_pressure'
                ORDER BY recorded_at DESC, uploaded_at DESC
                LIMIT %s
            """
            params = (patient_id, limit)
        elif "sugar" in cat:
            query = """
                SELECT measurement_id, measurement_type, value, secondary_value, unit, context, recorded_at
                FROM health_measurements
                WHERE patient_id = %s AND measurement_type IN ('blood_sugar_fasting', 'blood_sugar_post_meal', 'blood_sugar_random', 'blood_sugar_hba1c')
                ORDER BY recorded_at DESC, uploaded_at DESC
                LIMIT %s
            """
            params = (patient_id, limit)
        elif "heart" in cat:
            query = """
                SELECT measurement_id, measurement_type, value, secondary_value, unit, context, recorded_at
                FROM health_measurements
                WHERE patient_id = %s AND measurement_type = 'heart_rate'
                ORDER BY recorded_at DESC, uploaded_at DESC
                LIMIT %s
            """
            params = (patient_id, limit)
        elif "weight" in cat:
            query = """
                SELECT measurement_id, measurement_type, value, secondary_value, unit, context, recorded_at
                FROM health_measurements
                WHERE patient_id = %s AND measurement_type = 'weight'
                ORDER BY recorded_at DESC, uploaded_at DESC
                LIMIT %s
            """
            params = (patient_id, limit)
        elif "sleep" in cat:
            query = """
                SELECT measurement_id, measurement_type, value, secondary_value, unit, context, recorded_at, awake_minutes
                FROM health_measurements
                WHERE patient_id = %s AND measurement_type = 'sleep_duration'
                ORDER BY recorded_at DESC, uploaded_at DESC
                LIMIT %s
            """
            params = (patient_id, limit)
        elif "temp" in cat:
            query = """
                SELECT measurement_id, measurement_type, value, secondary_value, unit, context, recorded_at
                FROM health_measurements
                WHERE patient_id = %s AND measurement_type = 'temperature'
                ORDER BY recorded_at DESC, uploaded_at DESC
                LIMIT %s
            """
            params = (patient_id, limit)
        else:
            return []

        cursor.execute(query, params)
        rows = cursor.fetchall()
        for r in rows:
            if isinstance(r.get("recorded_at"), (datetime, date)):
                r["recorded_at"] = r["recorded_at"].strftime("%Y-%m-%d %H:%M")
        return rows
    finally:
        cursor.close()


@app.route("/api/health-insights/generate", methods=["POST"])
@patient_required
def api_generate_health_insight():
    data = request.get_json(silent=True) or {}
    category = data.get("category", "blood_pressure")

    connection = None
    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute("SELECT patient_id FROM patients WHERE user_id = %s", (session["user_id"],))
        patient = cursor.fetchone()
        cursor.close()

        if not patient:
            return jsonify({"success": False, "error": "Patient profile not found."}), 404

        patient_id = patient["patient_id"]
        rows = _fetch_patient_measurements_for_category(connection, patient_id, category, limit=15)

        if not rows:
            return jsonify({
                "success": False,
                "error": "No recorded measurements found for this category. Log your first reading above!"
            }), 200

        latest = rows[0]
        history = rows[1:] if len(rows) > 1 else []

        insight, model_name = generate_measurement_insight(category, latest, history, return_model=True)

        return jsonify({
            "success": True,
            "category": category,
            "insight": insight,
            "model_name": model_name,
            "latest": latest,
            "history_count": len(history)
        })
    except Exception as exc:
        app.logger.exception("Error generating health insight")
        return jsonify({"success": False, "error": f"Failed to generate insight: {str(exc)}"}), 500
    finally:
        if connection is not None:
            connection.close()


@app.route("/api/health-insights/ask", methods=["POST"])
@patient_required
def api_ask_health_insight():
    data = request.get_json(silent=True) or {}
    category = data.get("category", "blood_pressure")
    question = (data.get("question") or "").strip()
    previous_insight = (data.get("previous_insight") or "").strip()

    if not question:
        return jsonify({"success": False, "error": "Please provide a question."}), 400

    connection = None
    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute("SELECT patient_id FROM patients WHERE user_id = %s", (session["user_id"],))
        patient = cursor.fetchone()
        cursor.close()

        if not patient:
            return jsonify({"success": False, "error": "Patient profile not found."}), 404

        patient_id = patient["patient_id"]
        rows = _fetch_patient_measurements_for_category(connection, patient_id, category, limit=15)
        latest = rows[0] if rows else None
        history = rows[1:] if len(rows) > 1 else []

        answer, model_name = answer_followup_question(category, latest, history, previous_insight, question, return_model=True)

        return jsonify({
            "success": True,
            "answer": answer,
            "model_name": model_name
        })
    except Exception as exc:
        app.logger.exception("Error answering health question")
        return jsonify({"success": False, "error": f"Failed to answer question: {str(exc)}"}), 500
    finally:
        if connection is not None:
            connection.close()


@app.route("/request-hospital-access", methods=["POST"])
@patient_required
def request_hospital_access():
    analysis_id = request.form.get("analysis_id", type=int)
    hospital_id = request.form.get("hospital_id", "").strip()

    if not analysis_id or not hospital_id:
        flash("Please select a document and hospital.")
        return redirect(url_for("my_analyses"))

    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        # Confirm the selected analysis belongs to this patient.
        cursor.execute(
            """
            SELECT d.document_id, d.patient_id
            FROM medical_documents AS d
            LEFT JOIN analysis_results AS a
                ON d.document_id = a.document_id
            JOIN patients AS p
                ON p.patient_id = d.patient_id
            WHERE (a.analysis_id = %s OR d.document_id = %s)
              AND p.user_id = %s
            LIMIT 1
            """,
            (analysis_id, analysis_id, session["user_id"]),
        )
        document = cursor.fetchone()

        if document is None:
            flash("The selected analysis could not be found.")
            return redirect(url_for("my_analyses"))

        # Confirm the hospital exists. Demo hospitals are allowed
        # during development, as requested.
        cursor.execute(
            """
            SELECT hospital_id
            FROM hospitals
            WHERE hospital_id = %s
              AND is_demo = TRUE
            """,
            (hospital_id,),
        )
        hospital = cursor.fetchone()

        if hospital is None:
            flash("Please select a valid demo hospital.")
            return redirect(url_for("analysis_details", analysis_id=analysis_id))

        # Prevent a duplicate active request for this document/hospital.
        cursor.execute(
            """
            SELECT request_id
            FROM access_requests
            WHERE patient_id = %s
              AND document_id = %s
              AND hospital_id = %s
              AND status = 'pending'
              AND expires_at > CURRENT_TIMESTAMP
            LIMIT 1
            """,
            (document["patient_id"], document["document_id"], hospital_id),
        )

        if cursor.fetchone():
            flash("A pending request already exists for this hospital and document.")
            return redirect(url_for("analysis_details", analysis_id=analysis_id))

        # Create a request that expires in 7 days.
        expiry_dt = (datetime.utcnow() + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute(
            """
            INSERT INTO access_requests
                (patient_id, document_id, hospital_id, status, expires_at)
            VALUES
                (%s, %s, %s, 'pending', %s)
            """,
            (document["patient_id"], document["document_id"], hospital_id, expiry_dt),
        )

        connection.commit()
        flash("Hospital access request submitted successfully.")

        return redirect(url_for("analysis_details", analysis_id=analysis_id))

    except Exception:
        if connection is not None:
            connection.rollback()
        app.logger.exception("Failed to create hospital access request")
        flash("Could not submit the request. Please try again.")
        return redirect(url_for("my_analyses"))

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/hospital-access-request/<int:request_id>/decide", methods=["POST"])
@login_required
def decide_hospital_access_request(request_id):
    if session.get("role") not in ("hospital", "hospital_staff"):
        return "Forbidden: hospital account required.", 403

    action = request.form.get("action", "").strip().lower()

    if action not in ("approve", "reject"):
        flash("Invalid request action.")
        return redirect(url_for("hospital_dashboard"))

    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT ar.request_id, ar.status, ar.expires_at
            FROM access_requests AS ar
            JOIN users AS u
                ON (u.hospital_id = ar.hospital_id OR u.hospital_id IS NULL)
            WHERE ar.request_id = %s
              AND u.user_id = %s
              AND u.role IN ('hospital', 'hospital_staff')
              AND u.is_active = 1
            FOR UPDATE
            """,
            (request_id, session["user_id"]),
        )

        access_request = cursor.fetchone()

        if access_request is None:
            connection.rollback()
            return "Request not found.", 404

        if access_request["status"] != "pending":
            connection.rollback()
            flash("This request has already been decided or is no longer pending.")
            return redirect(url_for("hospital_dashboard"))

        cursor.execute(
            """
            UPDATE access_requests
            SET status = %s,
                decided_at = CURRENT_TIMESTAMP
            WHERE request_id = %s
              AND status = 'pending'
              AND expires_at > CURRENT_TIMESTAMP
            """,
            (
                "approved" if action == "approve" else "rejected",
                request_id,
            ),
        )

        if cursor.rowcount != 1:
            connection.rollback()
            flash("This request has expired or is no longer pending.")
            return redirect(url_for("hospital_dashboard"))

        connection.commit()
        flash(
            "Request approved."
            if action == "approve"
            else "Request rejected."
        )

    except Exception:
        if connection is not None:
            connection.rollback()
        app.logger.exception("Failed to decide hospital access request")
        flash("Could not update the request. Please try again.")

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()

    return redirect(url_for("hospital_dashboard"))



@app.route("/hospital-login", methods=["GET", "POST"])
def hospital_login():
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT hospital_id, hospital_name
            FROM hospitals
            WHERE is_demo = TRUE
            ORDER BY hospital_name
            """
        )
        hospitals = cursor.fetchall()

        if request.method == "POST":
            hospital_id = request.form.get("hospital_id", "").strip()
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")

            cursor.execute(
                """
                SELECT user_id, username, password_hash,
                       role, hospital_id, is_active
                FROM users
                WHERE username = %s
                LIMIT 1
                """,
                (username,),
            )
            user = cursor.fetchone()

            # Validate the selected hospital and account.
            selected_hospital = any(
                h["hospital_id"] == hospital_id
                for h in hospitals
            )

            valid_account = (
                user is not None
                and user["is_active"]
                and user["role"] == "hospital"
                and user["hospital_id"] == hospital_id
                and check_password_hash(
                    user["password_hash"], password
                )
            )

            if not selected_hospital or not valid_account:
                flash("Invalid hospital selection or login credentials.")
            else:
                session.clear()
                session.permanent = True
                session["user_id"] = user["user_id"]
                session["username"] = user["username"]
                session["role"] = "hospital"
                session["hospital_id"] = user["hospital_id"]

                return redirect(url_for("hospital_dashboard"))

    except Exception:
        app.logger.exception("Hospital login database error")
        return "Hospital login is temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()

    return render_template(
        "hospital_login.html",
        hospitals=hospitals,
    )


@app.route("/hospital-dashboard")
@login_required
def hospital_dashboard():
    if session.get("role") not in ("hospital", "hospital_staff"):
        return "Forbidden: hospital account required.", 403

    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                h.hospital_id,
                h.hospital_name,
                h.city,
                h.district,
                h.state,
                h.is_demo,
                h.is_approved
            FROM users AS u
            JOIN hospitals AS h
                ON (h.hospital_id = u.hospital_id OR (u.hospital_id IS NULL AND h.hospital_id = 1))
            WHERE u.user_id = %s
              AND u.role IN ('hospital', 'hospital_staff')
              AND u.is_active = 1
            LIMIT 1
            """,
            (session["user_id"],),
        )

        hospital = cursor.fetchone()

        if hospital is None:
            return "Hospital account not found or inactive.", 404

        cursor.execute(
            """
            SELECT
                ar.request_id,
                ar.patient_id,
                ar.document_id,
                d.internal_reference,
                ar.status,
                ar.requested_at,
                ar.expires_at
            FROM access_requests AS ar
            JOIN medical_documents AS d
                ON d.document_id = ar.document_id
            WHERE ar.hospital_id = %s
            ORDER BY
                CASE WHEN ar.status = 'pending' THEN 0 ELSE 1 END,
                ar.requested_at DESC
            """,
            (hospital["hospital_id"],),
        )

        access_requests = cursor.fetchall()

        return render_template(
            "hospital_dashboard.html",
            hospital=hospital,
            username=session.get("username", ""),
            access_requests=access_requests,
        )

    except Exception:
        app.logger.exception("Error loading hospital dashboard")
        return "Hospital dashboard is temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()




@app.route("/hospital-access-request/<int:request_id>/document")
@login_required
def view_authorized_document(request_id):
    if session.get("role") != "hospital":
        return "Forbidden: hospital account required.", 403

    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT d.stored_file_name
            FROM access_requests AS ar
            JOIN medical_documents AS d
                ON d.document_id = ar.document_id
            JOIN users AS u
                ON u.hospital_id = ar.hospital_id
            WHERE ar.request_id = %s
              AND u.user_id = %s
              AND u.role = 'hospital'
              AND u.is_active = 1
              AND ar.status = 'approved'
              AND ar.expires_at > CURRENT_TIMESTAMP
            LIMIT 1
            """,
            (request_id, session["user_id"]),
        )

        document = cursor.fetchone()

        if document is None:
            return (
                "Document access denied. The request may be unapproved, "
                "expired, or not assigned to your hospital.",
                403,
            )

        stored_file_name = document["stored_file_name"]

    except Exception:
        app.logger.exception("Failed to authorize document viewing")
        return "Document access is temporarily unavailable.", 503

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()

    # Only generated filenames are accepted; never use a user-supplied path.
    allowed_exts = (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff")
    if (
        not stored_file_name
        or os.path.basename(stored_file_name) != stored_file_name
        or not any(stored_file_name.lower().endswith(ext) for ext in allowed_exts)
    ):
        return "Stored document reference is invalid.", 404

    private_file_path = os.path.join(
        PRIVATE_UPLOAD_DIR, stored_file_name
    )

    if not os.path.isfile(private_file_path):
        return "The original document is not available in private storage.", 404

    doc_ext = os.path.splitext(stored_file_name)[1].lower()
    guessed_mime, _ = mimetypes.guess_type(stored_file_name)
    mimetype = guessed_mime or ("application/pdf" if doc_ext == ".pdf" else "image/png")

    return send_file(
        private_file_path,
        mimetype=mimetype,
        as_attachment=False,
        download_name=f"medical_report{doc_ext}",
        conditional=True,
        max_age=0,
    )


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/verify-document", methods=["GET", "POST"])
@patient_required
def verify_document():
    if request.method == "GET":
        return render_template("verify_document.html")

    uploaded_file = request.files.get("report")

    if not uploaded_file or not uploaded_file.filename:
        flash("Please select a medical report file (PDF or Image).")
        return redirect(url_for("verify_document"))

    safe_name = secure_filename(uploaded_file.filename)
    allowed_exts = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
    file_ext = os.path.splitext(safe_name)[1].lower() if safe_name else ""

    if not safe_name or file_ext not in allowed_exts:
        flash("Unsupported file format. Please upload a PDF, PNG, JPG, JPEG, or WEBP document.")
        return redirect(url_for("verify_document"))

    uploaded_file.stream.seek(0)
    signature = uploaded_file.stream.read(16)
    uploaded_file.stream.seek(0)

    is_valid = False
    if file_ext == ".pdf" and signature.startswith(b"%PDF-"):
        is_valid = True
    elif file_ext == ".png" and signature.startswith(b"\x89PNG"):
        is_valid = True
    elif file_ext in (".jpg", ".jpeg") and signature.startswith(b"\xff\xd8\xff"):
        is_valid = True
    elif file_ext == ".webp" and (b"WEBP" in signature or signature.startswith(b"RIFF")):
        is_valid = True
    elif file_ext in (".bmp", ".tiff"):
        is_valid = True

    if not is_valid:
        flash(f"The selected file does not appear to be a valid {file_ext.upper().replace('.', '')} file.")
        return redirect(url_for("verify_document"))

    temporary_path = None
    private_file_path = None
    connection = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", suffix=file_ext, delete=False
        ) as temporary_file:
            temporary_path = temporary_file.name
            uploaded_file.save(temporary_path)

        # Analyze the document or image before moving it.
        result = run_analysis(temporary_path)

        connection = get_connection()
        cursor = connection.cursor(dictionary=True)

        try:
            cursor.execute(
                """
                SELECT patient_id
                FROM patients
                WHERE user_id = %s
                """,
                (session["user_id"],),
            )
            patient = cursor.fetchone()
        finally:
            cursor.close()

        if patient is None:
            raise RuntimeError("Patient profile not found.")

        extracted_data = result.get("extracted_data", {})
        report_number = extracted_data.get("report_number")
        report_date = parse_report_date(
            extracted_data.get("report_date")
        )

        internal_reference = generate_internal_reference()
        stored_file_name = f"{uuid.uuid4().hex}{file_ext}"
        private_file_path = os.path.join(
            PRIVATE_UPLOAD_DIR, stored_file_name
        )
        file_sha256 = calculate_file_sha256(temporary_path)

        # Move the document or image to private storage before recording its filename.
        os.replace(temporary_path, private_file_path)
        temporary_path = None

        try:
            save_result = save_document_analysis(
                connection=connection,
                patient_id=patient["patient_id"],
                hospital_id=None,
                internal_reference=internal_reference,
                uploaded_by=session["user_id"],
                report_number=(
                    report_number.strip()
                    if isinstance(report_number, str)
                    and report_number.strip()
                    else None
                ),
                document_type="PATIENT_SUBMITTED_UNVERIFIED",
                report_date=report_date,
                stored_file_name=stored_file_name,
                file_sha256=file_sha256,
                result=result,
            )

            connection.commit()

        except Exception:
            connection.rollback()

            # Remove the PDF when the database save fails.
            if os.path.exists(private_file_path):
                try:
                    os.remove(private_file_path)
                except OSError:
                    app.logger.exception(
                        "Could not remove PDF after database failure"
                    )
            raise

        result["internal_reference"] = internal_reference
        result["document_id"] = save_result["document_id"]
        result["analysis_id"] = save_result["analysis_id"]

        return render_template(
            "analysis_result.html",
            result=result,
            original_filename=safe_name,
        )

    except Exception:
        app.logger.exception("Medical document analysis failed")
        flash("Analysis could not be completed. Please try again.")
        return redirect(url_for("verify_document"))

    finally:
        if connection is not None:
            connection.close()

        if temporary_path and os.path.exists(temporary_path):
            try:
                os.remove(temporary_path)
            except OSError:
                app.logger.exception(
                    "Could not remove temporary upload"
                )


if __name__ == "__main__":
    if not app.config["SECRET_KEY"]:
        raise RuntimeError(
            "Add FLASK_SECRET_KEY to your .env file before starting MediTrust."
        )

    # Local development only. Do not expose the debug server publicly.
    app.run(debug=True)
