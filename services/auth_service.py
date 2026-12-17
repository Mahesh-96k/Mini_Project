import os
import hashlib
import smtplib
import ssl
import socket
import secrets
import logging
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from dotenv import load_dotenv

from core.extensions import db
from models.user import User, EmailOTP, LoginActivity, AuditTrailLog, APIToken

logger = logging.getLogger("meditrust.auth")


def generate_and_store_otp(user_id: int, purpose: str = "login", validity_minutes: int = 5, cooldown_seconds: int = 60) -> str:
    """
    Generate a cryptographically secure 6-digit OTP, enforcing a cooldown
    and invalidating prior unconsumed OTPs for this user and purpose.
    """
    # Enforce request cooldown
    recent = (
        EmailOTP.query.filter_by(user_id=user_id, purpose=purpose, is_used=False)
        .order_by(EmailOTP.created_at.desc())
        .first()
    )
    if recent:
        elapsed = (datetime.utcnow() - recent.created_at).total_seconds()
        if elapsed < cooldown_seconds:
            wait_time = int(cooldown_seconds - elapsed)
            raise ValueError(f"Please wait {wait_time} second(s) before requesting a new security code.")

    # Invalidate previous unused OTPs for this purpose
    EmailOTP.query.filter_by(user_id=user_id, purpose=purpose, is_used=False).update({"is_used": True})

    # Generate 6-digit OTP (100000 - 999999)
    otp_code = f"{secrets.randbelow(900000) + 100000}"
    expires_at = datetime.utcnow() + timedelta(minutes=validity_minutes)

    new_otp = EmailOTP(
        user_id=user_id,
        otp_code=otp_code,
        purpose=purpose,
        expires_at=expires_at,
        is_used=False,
        attempts=0,
    )
    db.session.add(new_otp)
    db.session.commit()
    return otp_code


def verify_otp(user_id: int, submitted_code: str, purpose: str = "login"):
    """
    Verify submitted OTP with constant-time comparison, expiry check,
    and maximum attempt tracking.
    """
    if not submitted_code:
        return False, "Security code is required."

    submitted_code = str(submitted_code).strip()
    record = (
        EmailOTP.query.filter_by(user_id=user_id, purpose=purpose)
        .order_by(EmailOTP.created_at.desc())
        .first()
    )

    if not record:
        return False, "No verification request found. Please request a new code."

    if record.is_used:
        return False, "This security code has already been used. Please request a new one."

    if datetime.utcnow() > record.expires_at:
        return False, "This security code has expired (valid for 5 minutes). Please request a new one."

    # Track attempts
    record.attempts += 1
    if record.attempts > 5:
        record.is_used = True
        db.session.commit()
        return False, "Too many failed attempts. This code has been invalidated for security."

    if not secrets.compare_digest(record.otp_code, submitted_code):
        db.session.commit()
        return False, f"Incorrect security code ({5 - record.attempts} attempts remaining). Please check and try again."

    # Mark as successfully consumed
    record.is_used = True
    db.session.commit()
    return True, "Verification successful."


def send_smtp_email(to_email: str, subject: str, body_html: str, body_text: str = None):
    """
    Deliver email via Gmail SMTP (TLS 587).
    Guarantees no silent simulation: returns exact delivery status or diagnostic error.
    """
    BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env_path = os.path.join(BASE_DIR, ".env")
    if os.path.exists(env_path):
        load_dotenv(env_path, override=True)
    else:
        load_dotenv(override=True)

    mail_server = os.getenv("MAIL_SERVER", "smtp.gmail.com").strip()
    mail_port = int(os.getenv("MAIL_PORT", "587"))
    mail_username = os.getenv("MAIL_USERNAME", "").strip()
    mail_password = os.getenv("MAIL_PASSWORD", "").strip()
    sender_email = os.getenv("MAIL_DEFAULT_SENDER", mail_username or "noreply@meditrust.local").strip()

    if not mail_username or not mail_password:
        err_msg = (
            "Gmail SMTP is not configured in .env. "
            "Please configure MAIL_USERNAME and MAIL_PASSWORD (16-character Google App Password)."
        )
        logger.warning(err_msg)
        return False, err_msg

    # Sanitize password: strip spaces commonly copied from Google App Password UI
    sanitized_password = mail_password.replace(" ", "")

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = f"MediTrust Healthcare <{sender_email}>"
        msg["To"] = to_email

        if body_text:
            msg.attach(MIMEText(body_text, "plain", "utf-8"))
        msg.attach(MIMEText(body_html, "html", "utf-8"))

        context = ssl.create_default_context()
        with smtplib.SMTP(mail_server, mail_port, timeout=15) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(mail_username, sanitized_password)
            server.send_message(msg)

        logger.info(f"Email delivered successfully to {to_email}")
        return True, "Security code delivered successfully to your Gmail inbox."

    except smtplib.SMTPAuthenticationError as auth_err:
        err_msg = (
            "Gmail SMTP Authentication Failed. "
            "Ensure 2-Step Verification is active on your Google account and you are using a generated 16-character App Password."
        )
        logger.error(f"{err_msg}: {auth_err}")
        return False, err_msg

    except (smtplib.SMTPConnectError, socket.timeout) as net_err:
        err_msg = f"Unable to reach Gmail SMTP server ({mail_server}:{mail_port}). Please verify network connection."
        logger.error(f"{err_msg}: {net_err}")
        return False, err_msg

    except Exception as exc:
        err_msg = f"Failed to deliver email: {str(exc)}"
        logger.exception(err_msg)
        return False, err_msg


def send_registration_otp(email: str, otp_code: str, name: str = "New User"):
    subject = f"Verify Your Email — MediTrust Account Activation: {otp_code}"
    body_html = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8">
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #f8fafc; margin: 0; padding: 24px; }}
        .box {{ max-width: 500px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; overflow: hidden; }}
        .hdr {{ background: linear-gradient(135deg, #087E75, #0a9388); padding: 28px; text-align: center; color: #fff; }}
        .cnt {{ padding: 32px 28px; color: #334155; line-height: 1.6; }}
        .code {{ background: #f0fdfa; border: 2px dashed #087E75; border-radius: 10px; padding: 18px; text-align: center; font-size: 36px; font-weight: 800; letter-spacing: 8px; color: #087E75; margin: 20px 0; font-family: monospace; }}
        .ftr {{ background: #f1f5f9; padding: 16px; text-align: center; font-size: 12px; color: #64748b; }}
    </style>
    </head>
    <body>
    <div class="box">
        <div class="hdr"><h2>MediTrust Healthcare</h2><p style="margin:4px 0 0;font-size:13px;">Account Activation</p></div>
        <div class="cnt">
            <p>Hello <strong>{name}</strong>,</p>
            <p>Thank you for registering. Enter the 6-digit verification code below to activate your account:</p>
            <div class="code">{otp_code}</div>
            <p style="font-size:12px;color:#64748b;">This activation code expires in 5 minutes.</p>
        </div>
        <div class="ftr">© 2026 MediTrust Healthcare Platform · Medical Report Fraud Detection System</div>
    </div>
    </body>
    </html>
    """
    body_text = f"Hello {name},\n\nYour MediTrust account activation code is: {otp_code}\nThis code expires in 5 minutes."
    return send_smtp_email(email, subject, body_html, body_text)


def send_login_2fa_otp(email: str, otp_code: str, username: str = "User"):
    subject = f"Your MediTrust 2-Step Verification Code: {otp_code}"
    body_html = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8">
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #f8fafc; margin: 0; padding: 24px; }}
        .box {{ max-width: 500px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; overflow: hidden; }}
        .hdr {{ background: linear-gradient(135deg, #087E75, #0a9388); padding: 28px; text-align: center; color: #fff; }}
        .cnt {{ padding: 32px 28px; color: #334155; line-height: 1.6; }}
        .code {{ background: #f0fdfa; border: 2px dashed #087E75; border-radius: 10px; padding: 18px; text-align: center; font-size: 36px; font-weight: 800; letter-spacing: 8px; color: #087E75; margin: 20px 0; font-family: monospace; }}
        .alert {{ background: #fff1f2; border-left: 4px solid #f43f5e; padding: 10px 14px; font-size: 12px; color: #9f1239; margin-top: 20px; }}
        .ftr {{ background: #f1f5f9; padding: 16px; text-align: center; font-size: 12px; color: #64748b; }}
    </style>
    </head>
    <body>
    <div class="box">
        <div class="hdr"><h2>MediTrust Healthcare</h2><p style="margin:4px 0 0;font-size:13px;">Two-Step Verification</p></div>
        <div class="cnt">
            <p>Hello <strong>{username}</strong>,</p>
            <p>A sign-in request was initiated for your MediTrust account. Enter this security code to complete verification:</p>
            <div class="code">{otp_code}</div>
            <p style="font-size:12px;color:#64748b;">Valid for 5 minutes.</p>
            <div class="alert">🔒 Security Notice: Never share your verification code with anyone. MediTrust staff will never ask for it.</div>
        </div>
        <div class="ftr">© 2026 MediTrust Healthcare Platform · Medical Report Fraud Detection System</div>
    </div>
    </body>
    </html>
    """
    body_text = f"Hello {username},\n\nYour MediTrust 2-Step Verification Code is: {otp_code}\nValid for 5 minutes."
    return send_smtp_email(email, subject, body_html, body_text)


def send_password_reset_otp(email: str, otp_code: str, username: str = "User"):
    subject = f"Reset Your MediTrust Password — Verification Code: {otp_code}"
    body_html = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8">
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #f8fafc; margin: 0; padding: 24px; }}
        .box {{ max-width: 500px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; overflow: hidden; }}
        .hdr {{ background: #b91c1c; padding: 28px; text-align: center; color: #fff; }}
        .cnt {{ padding: 32px 28px; color: #334155; line-height: 1.6; }}
        .code {{ background: #fef2f2; border: 2px dashed #b91c1c; border-radius: 10px; padding: 18px; text-align: center; font-size: 36px; font-weight: 800; letter-spacing: 8px; color: #b91c1c; margin: 20px 0; font-family: monospace; }}
        .ftr {{ background: #f1f5f9; padding: 16px; text-align: center; font-size: 12px; color: #64748b; }}
    </style>
    </head>
    <body>
    <div class="box">
        <div class="hdr"><h2>MediTrust Security</h2><p style="margin:4px 0 0;font-size:13px;">Password Reset Request</p></div>
        <div class="cnt">
            <p>Hello <strong>{username}</strong>,</p>
            <p>We received a request to reset your MediTrust password. Use this verification code to confirm the reset:</p>
            <div class="code">{otp_code}</div>
            <p style="font-size:12px;color:#64748b;">Valid for 5 minutes. If you did not make this request, please ignore this email.</p>
        </div>
        <div class="ftr">© 2026 MediTrust Healthcare Platform · Medical Report Fraud Detection System</div>
    </div>
    </body>
    </html>
    """
    body_text = f"Hello {username},\n\nYour MediTrust password reset code is: {otp_code}\nValid for 5 minutes."
    return send_smtp_email(email, subject, body_html, body_text)


def send_verification_decision_email(
    to_email: str,
    recipient_name: str,
    document_id: int,
    filename: str,
    decision: str,
    reviewer_name: str,
    notes: str = None,
    rejection_reason: str = None,
):
    """Dispatches a Gmail SMTP notification email on verification approval or rejection."""
    from flask import current_app, has_app_context

    if not to_email:
        return False, "No recipient email configured."

    if has_app_context() and current_app.config.get("TESTING") and not current_app.config.get("MAIL_SEND_IN_TESTS"):
        return False, "Email dispatch skipped in TESTING mode."

    decision_upper = (decision or "verified").upper()
    accent = "#16a34a" if decision_upper == "VERIFIED" else "#dc2626"
    subject = f"MediTrust Document Verification Update (#{document_id}): {decision_upper}"
    reason_block = f"<p><strong>Rejection Reason:</strong> {rejection_reason}</p>" if rejection_reason else ""
    notes_block = f"<p><strong>Reviewer Notes:</strong> {notes}</p>" if notes else ""
    body_html = f"""
    <!DOCTYPE html>
    <html>
    <head><meta charset="utf-8"></head>
    <body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#f8fafc;padding:24px;">
        <div style="max-width:540px;margin:0 auto;background:#fff;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
            <div style="background:{accent};color:#fff;padding:22px 26px;">
                <h2 style="margin:0;">Verification Status: {decision_upper}</h2>
                <p style="margin:4px 0 0;font-size:13px;">MediTrust Document Authentication Platform</p>
            </div>
            <div style="padding:24px 26px;color:#334155;line-height:1.6;">
                <p>Hello <strong>{recipient_name or 'User'}</strong>,</p>
                <p>Human forensic review has completed for document <strong>#{document_id} ({filename})</strong>.</p>
                <p><strong>Decision:</strong> {decision_upper}<br/><strong>Reviewed By:</strong> {reviewer_name}</p>
                {reason_block}
                {notes_block}
            </div>
            <div style="background:#f1f5f9;padding:14px;text-align:center;font-size:12px;color:#64748b;">
                MediTrust Automated Verification &amp; Fraud Detection System
            </div>
        </div>
    </body>
    </html>
    """
    body_text = (
        f"Hello {recipient_name or 'User'},\n\n"
        f"Verification Decision for Doc #{document_id} ({filename}): {decision_upper}\n"
        f"Reviewed By: {reviewer_name}\n"
        + (f"Rejection Reason: {rejection_reason}\n" if rejection_reason else "")
        + (f"Reviewer Notes: {notes}\n" if notes else "")
    )
    return send_smtp_email(to_email, subject, body_html, body_text)


def log_login_activity(username: str, status: str, user_id: int = None, ip: str = None, user_agent: str = None):
    activity = LoginActivity(
        user_id=user_id,
        username_attempted=username,
        ip_address=ip or "127.0.0.1",
        user_agent=(user_agent or "")[:255],
        status=status,
    )
    db.session.add(activity)
    db.session.commit()


def log_audit_trail(user_id: int, action_type: str, details: str = None, ip_address: str = None):
    audit = AuditTrailLog(
        user_id=user_id,
        action_type=action_type,
        details=details,
        ip_address=ip_address or "127.0.0.1",
    )
    db.session.add(audit)
    db.session.commit()


def _hash_api_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token).encode("utf-8")).hexdigest()


def generate_api_token(
    user_id: int,
    token_name: str,
    scopes: str = "read",
    expires_days: int = 90,
    ip_address: str = None,
) -> tuple[APIToken, str]:
    """Issues a cryptographically random Bearer / X-API-Key token and persists only its SHA-256 hash."""
    APIToken.__table__.create(db.engine, checkfirst=True)
    raw_secret = f"mt_live_{secrets.token_urlsafe(32)}"
    token_hash = _hash_api_token(raw_secret)
    expires_at = datetime.utcnow() + timedelta(days=int(expires_days)) if expires_days else None

    token_row = APIToken(
        user_id=user_id,
        token_name=(token_name or "API Client").strip()[:100],
        token_prefix=raw_secret[:14],
        token_hash=token_hash,
        scopes=(scopes or "read").strip()[:255],
        is_active=True,
        expires_at=expires_at,
        created_at=datetime.utcnow(),
    )
    db.session.add(token_row)
    db.session.add(AuditTrailLog(
        user_id=user_id,
        action_type="API_TOKEN_CREATED",
        details=f"Issued API token '{token_row.token_name}' ({token_row.token_prefix}...) with scopes [{token_row.scopes}].",
        ip_address=ip_address or "127.0.0.1",
    ))
    db.session.commit()
    return token_row, raw_secret


def authenticate_api_token(raw_token: str, required_scope: str = None):
    """
    Validates a Bearer / X-API-Key token in constant time.
    Returns (User, APIToken, None) on success or (None, None, error_message) on failure.
    """
    if not raw_token or not str(raw_token).strip():
        return None, None, "Missing API authentication token."

    APIToken.__table__.create(db.engine, checkfirst=True)
    candidate_hash = _hash_api_token(str(raw_token).strip())
    token_row = APIToken.query.filter_by(token_hash=candidate_hash).first()
    if not token_row or not secrets.compare_digest(token_row.token_hash, candidate_hash):
        return None, None, "Invalid API token."

    if not token_row.is_active:
        return None, None, "API token has been revoked."

    if token_row.expires_at and datetime.utcnow() > token_row.expires_at:
        return None, None, "API token has expired."

    user = User.query.get(token_row.user_id)
    if not user or not user.is_active:
        return None, None, "API token owner account is inactive."

    if required_scope:
        granted = {s.strip().lower() for s in (token_row.scopes or "").split(",") if s.strip()}
        if required_scope.lower() not in granted and "admin" not in granted and "*" not in granted:
            return None, None, f"API token lacks required scope '{required_scope}'."

    token_row.last_used_at = datetime.utcnow()
    db.session.commit()
    return user, token_row, None


def revoke_api_token(token_id: int, actor_user_id: int, is_admin: bool = False, ip_address: str = None) -> bool:
    """Revokes an existing API token and records an audit log entry."""
    APIToken.__table__.create(db.engine, checkfirst=True)
    token_row = APIToken.query.get(token_id)
    if not token_row:
        return False
    if not is_admin and token_row.user_id != actor_user_id:
        return False

    token_row.is_active = False
    db.session.add(AuditTrailLog(
        user_id=actor_user_id,
        action_type="API_TOKEN_REVOKED",
        details=f"Revoked API token #{token_row.token_id} ('{token_row.token_name}').",
        ip_address=ip_address or "127.0.0.1",
    ))
    db.session.commit()
    return True


def list_user_api_tokens(user_id: int) -> list:
    APIToken.__table__.create(db.engine, checkfirst=True)
    rows = APIToken.query.filter_by(user_id=user_id).order_by(APIToken.created_at.desc()).all()
    return [r.to_dict() for r in rows]
