import re
import time
from datetime import datetime, timedelta
from functools import wraps
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, current_app, jsonify, g

from core.extensions import db
from models.user import User, EmailOTP, LoginActivity, AuditTrailLog, APIToken, EncryptedMedicalRecord
from services.auth_service import (
    generate_and_store_otp,
    verify_otp,
    send_registration_otp,
    send_login_2fa_otp,
    send_password_reset_otp,
    log_login_activity,
    log_audit_trail,
    generate_api_token,
    authenticate_api_token,
    revoke_api_token,
    list_user_api_tokens,
)

auth_bp = Blueprint("auth", __name__)


@auth_bp.app_context_processor
def inject_auth_url_aliases():
    def auth_url_for(endpoint, **values):
        alias_map = {
            "login": "auth.login",
            "register": "auth.register",
            "verify_otp": "auth.verify_otp_route",
            "verify_registration_otp": "auth.verify_registration_otp",
            "logout": "auth.logout",
            "forgot_password": "auth.forgot_password",
            "reset_password": "auth.reset_password",
        }
        target = alias_map.get(endpoint, endpoint)
        try:
            return url_for(target, **values)
        except Exception:
            return url_for(endpoint, **values)
    return dict(url_for=auth_url_for)


# ---------------------------------------------------------
# Security Middleware: Idle Session Expiration & API Auth
# ---------------------------------------------------------

def _is_api_request() -> bool:
    if request.path.startswith("/api/") or "/api/" in request.path:
        return True
    if request.headers.get("Authorization") or request.headers.get("X-API-Key"):
        return True
    accept = request.headers.get("Accept", "")
    return request.is_json or ("application/json" in accept and "text/html" not in accept)


def _extract_bearer_or_api_key() -> str:
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return request.headers.get("X-API-Key", "").strip()


@auth_bp.before_app_request
def enforce_session_expiry_and_api_auth():
    if request.endpoint == "static":
        return None

    # 1. Stateless Bearer / X-API-Key authentication
    raw_token = _extract_bearer_or_api_key()
    if raw_token:
        user, token_row, err_msg = authenticate_api_token(raw_token)
        if not user:
            return jsonify({"success": False, "error": err_msg}), 401
        g.api_user = user
        g.api_token = token_row
        session.clear()
        session["user_id"] = user.user_id
        session["username"] = user.username
        session["role"] = user.role
        session["full_name"] = user.full_name
        session["hospital_name"] = user.hospital_name
        session["_api_stateless"] = True
        return None

    # 2. Automatic Server-Side Session Expiration on Inactivity
    if "user_id" in session and not session.get("_api_stateless"):
        timeout_sec = int(current_app.config.get("SESSION_IDLE_TIMEOUT_SECONDS", 1800))
        now_ts = time.time()
        last_ts = session.get("last_activity_ts")
        if last_ts is not None and (now_ts - float(last_ts)) > timeout_sec:
            expired_uid = session.get("user_id")
            idle_seconds = int(now_ts - float(last_ts))
            session.clear()
            try:
                log_audit_trail(
                    expired_uid,
                    "SESSION_EXPIRED",
                    f"Automatic session expiration after {idle_seconds}s of inactivity.",
                    ip_address=request.remote_addr,
                )
            except Exception:
                db.session.rollback()

            if _is_api_request():
                return jsonify({
                    "success": False,
                    "error": "Session expired due to inactivity.",
                    "session_expired": True,
                }), 401
            flash("Your session has automatically expired due to inactivity. Please sign in again.", "warning")
            return redirect(url_for("auth.login"))

        session["last_activity_ts"] = now_ts
    return None


@auth_bp.after_app_request
def clear_stateless_api_session(response):
    if session.pop("_api_stateless", False):
        session.clear()
        session.modified = False
    return response


# ---------------------------------------------------------
# RBAC Decorators
# ---------------------------------------------------------

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session and not getattr(g, "api_user", None):
            if _is_api_request():
                return jsonify({"success": False, "error": "Authentication required."}), 401
            flash("Please sign in to access this page.")
            return redirect(url_for("auth.login"))
        return f(*args, **kwargs)
    return decorated_function


def api_auth_required(required_scope: str = None, token_only: bool = False):
    """Protects REST API endpoints using Bearer/X-API-Key tokens (and optionally verified sessions)."""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            api_token = getattr(g, "api_token", None)
            api_user = getattr(g, "api_user", None)
            if token_only and not api_token:
                return jsonify({"success": False, "error": "API Bearer token or X-API-Key required."}), 401

            if api_token and required_scope:
                granted = {s.strip().lower() for s in (api_token.scopes or "").split(",") if s.strip()}
                if required_scope.lower() not in granted and "admin" not in granted and "*" not in granted:
                    return jsonify({"success": False, "error": f"Insufficient API token scope '{required_scope}' required."}), 403

            if not api_user and "user_id" not in session:
                return jsonify({"success": False, "error": "API authentication required."}), 401

            return f(*args, **kwargs)
        return decorated_function
    return decorator


def role_required(*allowed_roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if "user_id" not in session and not getattr(g, "api_user", None):
                if _is_api_request():
                    return jsonify({"success": False, "error": "Authentication required."}), 401
                flash("Please sign in to access this page.")
                return redirect(url_for("auth.login"))
            user_role = session.get("role") or (g.api_user.role if getattr(g, "api_user", None) else "patient")
            if user_role not in allowed_roles and user_role != "admin":
                if _is_api_request():
                    return jsonify({"success": False, "error": f"Role '{user_role}' is not authorized."}), 403
                flash(f"Access Denied: Your account role ({user_role}) is not authorized for this resource.")
                # Redirect to appropriate dashboard
                return redirect_role_dashboard(user_role)
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def admin_required(f):
    return role_required("admin")(f)


def reviewer_required(f):
    return role_required("admin", "reviewer")(f)


def hospital_staff_required(f):
    return role_required("admin", "hospital_staff")(f)


def lab_staff_required(f):
    return role_required("admin", "lab_staff")(f)


def patient_required(f):
    return role_required("admin", "patient")(f)


def redirect_role_dashboard(role: str):
    if role == "admin":
        return redirect(url_for("auth.admin_dashboard"))
    elif role == "reviewer":
        return redirect(url_for("auth.reviewer_dashboard"))
    elif role == "hospital_staff":
        return redirect(url_for("auth.hospital_dashboard"))
    elif role == "lab_staff":
        return redirect(url_for("auth.lab_dashboard"))
    return redirect(url_for("auth.patient_dashboard"))


# ---------------------------------------------------------
# Authentication Routes
# ---------------------------------------------------------

@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect_role_dashboard(session.get("role", "patient"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role", "patient").strip().lower()
        hospital_name = request.form.get("hospital_name", "").strip() or None
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        # Validate inputs
        if not full_name or not username or not email or not password:
            flash("Please complete all required fields.")
            return render_template("register.html"), 400

        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            flash("Please enter a valid email address.")
            return render_template("register.html"), 400

        if len(password) < 8:
            flash("Password must be at least 8 characters in length.")
            return render_template("register.html"), 400

        if password != confirm_password:
            flash("Passwords do not match.")
            return render_template("register.html"), 400

        if role not in User.VALID_ROLES:
            role = "patient"

        # Check existing username
        if User.query.filter_by(username=username).first():
            flash("This username is already taken. Please choose another.")
            return render_template("register.html"), 409

        # Check existing email
        if User.query.filter_by(email=email).first():
            flash("An account with this email address already exists.")
            return render_template("register.html"), 409

        try:
            # Create account with is_active=False (Must verify via Gmail OTP)
            new_user = User(
                username=username,
                email=email,
                role=role,
                full_name=full_name,
                hospital_name=hospital_name,
                is_active=False,
            )
            new_user.set_password(password)
            db.session.add(new_user)
            db.session.commit()

            # Generate activation OTP
            otp_code = generate_and_store_otp(new_user.user_id, purpose="registration")

            # Dispatch real email via Gmail SMTP
            sent_ok, send_msg = send_registration_otp(email, otp_code, full_name)

            session["pending_reg_user_id"] = new_user.user_id
            session["pending_reg_email"] = email
            session["pending_reg_name"] = full_name

            if sent_ok:
                flash(f"Account registered! A 6-digit activation code was dispatched to {email}.")
            else:
                flash(f"Account registered! Email dispatch notice: {send_msg}. You can enter your code if received or click Resend.")

            return redirect(url_for("auth.verify_registration_otp"))

        except Exception as e:
            db.session.rollback()
            current_app.logger.exception("Registration error")
            flash("Registration service encountered an error. Please try again.")
            return render_template("register.html"), 500

    return render_template("register.html")


@auth_bp.route("/verify-registration-otp", methods=["GET", "POST"])
def verify_registration_otp():
    pending_user_id = session.get("pending_reg_user_id")
    pending_email = session.get("pending_reg_email")
    pending_name = session.get("pending_reg_name", "User")

    if not pending_user_id or not pending_email:
        flash("No pending registration session found. Please register or sign in.")
        return redirect(url_for("auth.register"))

    if request.method == "POST":
        action = request.form.get("action", "verify").strip()

        if action == "resend":
            try:
                otp_code = generate_and_store_otp(pending_user_id, purpose="registration")
                sent_ok, send_msg = send_registration_otp(pending_email, otp_code, pending_name)
                if sent_ok:
                    flash(f"A new activation code has been delivered to {pending_email}.")
                else:
                    flash(f"Could not deliver email: {send_msg}")
            except ValueError as ve:
                flash(str(ve))
            except Exception as e:
                current_app.logger.exception("Error resending registration OTP")
                flash("Could not resend code. Please try again later.")

            return render_template("verify_registration_otp.html", email=pending_email)

        else:
            submitted_code = request.form.get("otp_code", "").strip()
            is_valid, msg = verify_otp(pending_user_id, submitted_code, purpose="registration")

            if is_valid:
                user = User.query.get(pending_user_id)
                if user:
                    user.is_active = True
                    db.session.commit()
                    log_audit_trail(user.user_id, "ACCOUNT_ACTIVATION", f"User {user.username} activated account via email OTP.")

                session.pop("pending_reg_user_id", None)
                session.pop("pending_reg_email", None)
                session.pop("pending_reg_name", None)

                flash("Account activated successfully! You may now log in.")
                return redirect(url_for("auth.login"))
            else:
                flash(msg)
                return render_template("verify_registration_otp.html", email=pending_email)

    return render_template("verify_registration_otp.html", email=pending_email)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect_role_dashboard(session.get("role", "patient"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        user = User.query.filter_by(username=username).first()

        # Check account lockout
        if user and user.lockout_until and user.lockout_until > datetime.utcnow():
            remaining_mins = int((user.lockout_until - datetime.utcnow()).total_seconds() / 60) + 1
            flash(f"Account locked due to consecutive failed attempts. Please try again in {remaining_mins} minute(s).")
            log_login_activity(username, "locked_out", user_id=user.user_id, ip=request.remote_addr, user_agent=request.user_agent.string)
            return render_template("login.html"), 403

        # Validate password
        if not user or not user.check_password(password):
            if user:
                user.failed_login_attempts += 1
                if user.failed_login_attempts >= 5:
                    user.lockout_until = datetime.utcnow() + timedelta(minutes=15)
                    flash("Too many failed attempts. Account temporarily locked for 15 minutes.")
                db.session.commit()
                log_login_activity(username, "failed_password", user_id=user.user_id, ip=request.remote_addr, user_agent=request.user_agent.string)
            else:
                log_login_activity(username, "failed_password", ip=request.remote_addr, user_agent=request.user_agent.string)

            flash("Invalid username or password.")
            return render_template("login.html"), 401

        # Check activation status
        if not user.is_active:
            session["pending_reg_user_id"] = user.user_id
            session["pending_reg_email"] = user.email
            session["pending_reg_name"] = user.full_name
            flash("Your account email is not yet verified. Please enter your 6-digit activation code.")
            log_login_activity(username, "inactive_account", user_id=user.user_id, ip=request.remote_addr, user_agent=request.user_agent.string)
            return redirect(url_for("auth.verify_registration_otp"))

        # Two-Step Verification (2FA) Initiation
        session.clear()
        session["pending_2fa_user_id"] = user.user_id
        session["pending_2fa_username"] = user.username
        session["pending_2fa_role"] = user.role
        session["pending_2fa_email"] = user.email

        try:
            otp_code = generate_and_store_otp(user.user_id, purpose="login")
            sent_ok, send_msg = send_login_2fa_otp(user.email, otp_code, user.username)
            if sent_ok:
                flash(f"A 6-digit security code has been sent to {user.email}.")
            else:
                flash(f"Security Code Dispatch Notice: {send_msg}")
        except ValueError as ve:
            flash(str(ve))
        except Exception as e:
            current_app.logger.exception("Failed to send 2FA OTP")
            flash("Could not dispatch security code. Please try again.")
            return redirect(url_for("auth.login"))

        return redirect(url_for("auth.verify_otp_route"))

    return render_template("login.html")


@auth_bp.route("/verify-otp", methods=["GET", "POST"])
def verify_otp_route():
    pending_user_id = session.get("pending_2fa_user_id")
    pending_email = session.get("pending_2fa_email")
    pending_username = session.get("pending_2fa_username", "User")

    if not pending_user_id:
        flash("Please sign in first to continue.")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        action = request.form.get("action", "verify").strip()

        if action == "resend":
            try:
                otp_code = generate_and_store_otp(pending_user_id, purpose="login")
                sent_ok, send_msg = send_login_2fa_otp(pending_email, otp_code, pending_username)
                if sent_ok:
                    flash(f"A new security code has been sent to {pending_email}.")
                else:
                    flash(f"Security Code Dispatch Notice: {send_msg}")
            except ValueError as ve:
                flash(str(ve))
            except Exception as e:
                current_app.logger.exception("Resend 2FA error")
                flash("Could not resend security code. Please try again.")

            return render_template("verify_otp.html", email=pending_email)

        else:
            submitted_code = request.form.get("otp_code", "").strip()
            is_valid, msg = verify_otp(pending_user_id, submitted_code, purpose="login")

            if is_valid:
                user = User.query.get(pending_user_id)
                session.permanent = True
                session["user_id"] = user.user_id
                session["username"] = user.username
                session["role"] = user.role
                session["full_name"] = user.full_name
                session["hospital_name"] = user.hospital_name
                session["last_activity_ts"] = time.time()

                # Update login stats
                user.last_login_at = datetime.utcnow()
                user.failed_login_attempts = 0
                user.lockout_until = None
                db.session.commit()

                log_login_activity(user.username, "success", user_id=user.user_id, ip=request.remote_addr, user_agent=request.user_agent.string)
                log_audit_trail(user.user_id, "USER_LOGIN_2FA", f"Successful sign-in with 2FA from {request.remote_addr}")

                session.pop("pending_2fa_user_id", None)
                session.pop("pending_2fa_username", None)
                session.pop("pending_2fa_role", None)
                session.pop("pending_2fa_email", None)

                flash(f"Welcome back, {user.full_name}! Two-step verification complete.")
                return redirect_role_dashboard(user.role)
            else:
                log_login_activity(pending_username, "failed_otp", user_id=pending_user_id, ip=request.remote_addr, user_agent=request.user_agent.string)
                flash(msg)
                return render_template("verify_otp.html", email=pending_email)

    return render_template("verify_otp.html", email=pending_email)


# Alias endpoint so both auth.verify_otp and auth.verify_otp_route resolve seamlessly
auth_bp.add_url_rule("/verify-otp", endpoint="verify_otp", view_func=verify_otp_route, methods=["GET", "POST"])


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()

        if user:
            try:
                otp_code = generate_and_store_otp(user.user_id, purpose="password_reset")
                sent_ok, send_msg = send_password_reset_otp(user.email, otp_code, user.username)
                session["reset_pwd_user_id"] = user.user_id
                session["reset_pwd_email"] = user.email

                if sent_ok:
                    flash(f"Password reset code sent to {user.email}.")
                else:
                    flash(f"Reset email notice: {send_msg}")
                return redirect(url_for("auth.reset_password"))
            except ValueError as ve:
                flash(str(ve))
            except Exception:
                flash("Could not generate reset code. Please try again.")
        else:
            # Prevent email enumeration by giving a neutral confirmation
            flash("If an account exists with that email, a password reset code has been sent.")
            return redirect(url_for("auth.login"))

    return render_template("auth/forgot_password.html")


@auth_bp.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    user_id = session.get("reset_pwd_user_id")
    email = session.get("reset_pwd_email")

    if not user_id:
        flash("Password reset session expired. Please request a new code.")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        submitted_code = request.form.get("otp_code", "").strip()
        new_password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(new_password) < 8:
            flash("Password must be at least 8 characters.")
            return render_template("auth/reset_password.html", email=email)

        if new_password != confirm_password:
            flash("Passwords do not match.")
            return render_template("auth/reset_password.html", email=email)

        is_valid, msg = verify_otp(user_id, submitted_code, purpose="password_reset")
        if is_valid:
            user = User.query.get(user_id)
            user.set_password(new_password)
            user.failed_login_attempts = 0
            user.lockout_until = None
            db.session.commit()

            log_audit_trail(user.user_id, "PASSWORD_RESET", f"Password reset confirmed via email OTP.")
            session.pop("reset_pwd_user_id", None)
            session.pop("reset_pwd_email", None)

            flash("Password updated successfully! Please sign in with your new password.")
            return redirect(url_for("auth.login"))
        else:
            flash(msg)
            return render_template("auth/reset_password.html", email=email)

    return render_template("auth/reset_password.html", email=email)


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    user_id = session.get("user_id")
    if user_id:
        log_audit_trail(user_id, "USER_LOGOUT", "User logged out securely.")
    session.clear()
    flash("You have been signed out successfully.")
    return redirect(url_for("auth.login"))


# ---------------------------------------------------------
# Role-Protected Dashboards (Placeholders for Step 5 & RBAC Testing)
# ---------------------------------------------------------

@auth_bp.route("/dashboard")
@login_required
@patient_required
def patient_dashboard():
    return render_template(
    "dashboard.html",
    user=session,
    full_name=session.get("full_name", "Patient")
    )


@auth_bp.route("/admin/dashboard")
@login_required
@admin_required
def admin_dashboard():
    users_list = User.query.order_by(User.created_at.desc()).limit(25).all()
    recent_activities = LoginActivity.query.order_by(LoginActivity.timestamp.desc()).limit(25).all()
    return render_template("auth/admin_dashboard.html", users=users_list, activities=recent_activities, user=session)


@auth_bp.route("/reviewer/dashboard")
@login_required
@reviewer_required
def reviewer_dashboard():
    return render_template("auth/reviewer_dashboard.html", user=session)


@auth_bp.route("/hospital/dashboard")
@login_required
@hospital_staff_required
def hospital_dashboard():
    user = User.query.get(session.get("user_id"))
    hosp_name = (user.hospital_name if user else None) or "Apollo Multi-Specialty Hospital"
    hosp_info = {
        "hospital_name": hosp_name,
        "hospital_code": "APOLLO-BLR-01",
        "location": "Bangalore, India",
    }
    return render_template(
        "hospital_dashboard.html",
        user=session,
        hospital=hosp_info,
        username=session.get("username", "Staff"),
        full_name=session.get("full_name", "Hospital Staff"),
    )


@auth_bp.route("/lab/dashboard")
@login_required
@lab_staff_required
def lab_dashboard():
    return render_template("auth/lab_dashboard.html", user=session)


@auth_bp.route("/login-activity")
@login_required
@admin_required
def login_activity_view():
    status_filter = request.args.get("status", "all").strip().lower()
    search = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)

    query = LoginActivity.query
    if status_filter != "all":
        query = query.filter_by(status=status_filter)
    if search:
        query = query.filter(LoginActivity.username_attempted.ilike(f"%{search}%"))

    pagination = query.order_by(LoginActivity.timestamp.desc()).paginate(page=page, per_page=25, error_out=False)
    return render_template(
        "auth/login_activity.html",
        pagination=pagination,
        activities=pagination.items,
        status_filter=status_filter,
        search_query=search,
        user=session,
    )


@auth_bp.route("/failed-logins")
@login_required
@admin_required
def failed_logins_view():
    page = request.args.get("page", 1, type=int)
    search = request.args.get("q", "").strip()

    query = LoginActivity.query.filter(
        LoginActivity.status.in_(["failed_password", "failed_otp", "locked_out", "inactive_account"])
    )
    if search:
        query = query.filter(LoginActivity.username_attempted.ilike(f"%{search}%"))

    pagination = query.order_by(LoginActivity.timestamp.desc()).paginate(page=page, per_page=25, error_out=False)

    total_failed = LoginActivity.query.filter(
        LoginActivity.status.in_(["failed_password", "failed_otp", "locked_out", "inactive_account"])
    ).count()
    locked_out_count = LoginActivity.query.filter_by(status="locked_out").count()

    metrics = {
        "total_failed": total_failed,
        "locked_out_count": locked_out_count,
    }

    return render_template(
        "auth/failed_logins.html",
        pagination=pagination,
        activities=pagination.items,
        metrics=metrics,
        search_query=search,
        user=session,
    )


# ---------------------------------------------------------
# Secure API Authentication & Security Management
# ---------------------------------------------------------

@auth_bp.route("/api-tokens", methods=["GET"])
@login_required
def api_tokens_view():
    user_id = session.get("user_id")
    tokens = list_user_api_tokens(user_id)
    new_raw_token = session.pop("newly_created_api_token", None)
    return render_template(
        "auth/api_tokens.html",
        tokens=tokens,
        new_raw_token=new_raw_token,
        user=session,
    )


@auth_bp.route("/api-tokens/create", methods=["POST"])
@login_required
def create_api_token_route():
    user_id = session.get("user_id")
    if request.is_json:
        data = request.get_json(silent=True) or {}
        token_name = data.get("token_name", "API Client")
        scopes = data.get("scopes", "read")
        expires_days = data.get("expires_days", 90)
    else:
        token_name = request.form.get("token_name", "API Client")
        scopes = request.form.get("scopes", "read")
        expires_days = request.form.get("expires_days", 90, type=int)

    token_row, raw_secret = generate_api_token(
        user_id=user_id,
        token_name=token_name,
        scopes=scopes,
        expires_days=expires_days,
        ip_address=request.remote_addr,
    )
    if request.is_json or _is_api_request():
        return jsonify({
            "success": True,
            "raw_token": raw_secret,
            "token": token_row.to_dict(),
        }), 201

    session["newly_created_api_token"] = raw_secret
    flash("API token created. Copy the raw secret now—it will not be displayed again.", "success")
    return redirect(url_for("auth.api_tokens_view"))


@auth_bp.route("/api-tokens/<int:token_id>/revoke", methods=["POST"])
@login_required
def revoke_api_token_route(token_id: int):
    user_id = session.get("user_id")
    is_admin = session.get("role") == "admin"
    ok = revoke_api_token(token_id, actor_user_id=user_id, is_admin=is_admin, ip_address=request.remote_addr)
    if request.is_json or _is_api_request():
        return jsonify({"success": ok}), 200 if ok else 404
    flash("API token revoked." if ok else "API token not found or unauthorized.", "info" if ok else "danger")
    return redirect(url_for("auth.api_tokens_view"))


@auth_bp.route("/api/whoami", methods=["GET"])
@api_auth_required(required_scope="read")
def api_whoami():
    """Returns authenticated caller identity, active RBAC role, and security policy info."""
    user = getattr(g, "api_user", None) or User.query.get(session.get("user_id"))
    tok = getattr(g, "api_token", None)
    return jsonify({
        "success": True,
        "auth_method": "api_token" if tok else "session",
        "user": user.to_dict() if user else None,
        "token": tok.to_dict() if tok else None,
        "session_idle_timeout_seconds": int(current_app.config.get("SESSION_IDLE_TIMEOUT_SECONDS", 1800)),
        "encryption_scheme": "Fernet-AES128-HMAC-SHA256",
    }), 200


@auth_bp.route("/api/security-status", methods=["GET"])
@login_required
@admin_required
def api_security_status():
    """Returns platform-wide security telemetry for administrators."""
    APIToken.__table__.create(db.engine, checkfirst=True)
    EncryptedMedicalRecord.__table__.create(db.engine, checkfirst=True)
    return jsonify({
        "success": True,
        "security": {
            "active_api_tokens": APIToken.query.filter_by(is_active=True).count(),
            "revoked_api_tokens": APIToken.query.filter_by(is_active=False).count(),
            "encrypted_vault_records": EncryptedMedicalRecord.query.count(),
            "files_encrypted_at_rest": EncryptedMedicalRecord.query.filter_by(file_encrypted_at_rest=True).count(),
            "failed_login_events": LoginActivity.query.filter(
                LoginActivity.status.in_(["failed_password", "failed_otp", "locked_out"])
            ).count(),
            "audit_log_entries": AuditTrailLog.query.count(),
            "session_idle_timeout_seconds": int(current_app.config.get("SESSION_IDLE_TIMEOUT_SECONDS", 1800)),
        },
    }), 200

