import os
import smtplib
import ssl
import socket
import secrets
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
import logging
from dotenv import load_dotenv

logger = logging.getLogger("meditrust.email")


def generate_and_store_otp(connection, user_id, purpose="login", validity_minutes=5, cooldown_seconds=60):
    """
    Generate a secure 6-digit OTP and store it in the email_otps table.
    Enforces a cooldown period between requests and invalidates any previous pending OTPs.
    """
    cursor = connection.cursor(dictionary=True)
    try:
        # Check cooldown to prevent rapid spam requests
        cursor.execute(
            """
            SELECT created_at
            FROM email_otps
            WHERE user_id = %s AND purpose = %s AND is_used = 0
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id, purpose)
        )
        recent = cursor.fetchone()
        if recent:
            elapsed = (datetime.now() - recent["created_at"]).total_seconds()
            if elapsed < cooldown_seconds:
                wait_time = int(cooldown_seconds - elapsed)
                raise ValueError(f"Please wait {wait_time} second(s) before requesting a new security code.")

        # Invalidate existing unused OTPs for this user and purpose
        cursor.execute(
            """
            UPDATE email_otps
            SET is_used = 1
            WHERE user_id = %s AND purpose = %s AND is_used = 0
            """,
            (user_id, purpose)
        )

        # Cryptographically secure 6-digit OTP (100000 - 999999)
        otp_code = f"{secrets.randbelow(900000) + 100000}"
        expires_at = datetime.now() + timedelta(minutes=validity_minutes)

        cursor.execute(
            """
            INSERT INTO email_otps (user_id, otp_code, purpose, expires_at, is_used)
            VALUES (%s, %s, %s, %s, 0)
            """,
            (user_id, otp_code, purpose, expires_at)
        )
        connection.commit()
        return otp_code
    finally:
        cursor.close()


def verify_otp(connection, user_id, submitted_code, purpose="login"):
    """
    Verify if the submitted OTP is valid, unused, and not expired.
    Uses constant-time comparison to prevent timing attacks.
    If valid, marks it as used.
    """
    if not submitted_code:
        return False, "Security code is required."

    submitted_code = str(submitted_code).strip()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT otp_id, otp_code, expires_at, is_used
            FROM email_otps
            WHERE user_id = %s AND purpose = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (user_id, purpose)
        )
        record = cursor.fetchone()

        if not record:
            return False, "No verification request found. Please request a new security code."

        if record["is_used"]:
            return False, "This security code has already been used. Please request a new one."

        if datetime.now() > record["expires_at"]:
            return False, "This security code has expired (valid for 5 minutes). Please request a new one."

        if not secrets.compare_digest(record["otp_code"], submitted_code):
            return False, "Incorrect security code. Please check and try again."

        # Mark OTP as used
        cursor.execute(
            "UPDATE email_otps SET is_used = 1 WHERE otp_id = %s",
            (record["otp_id"],)
        )
        connection.commit()
        return True, "Verification successful."
    finally:
        cursor.close()


def send_email(to_email, subject, body_html, body_text=None, attachment_path=None, attachment_filename=None):
    """
    Sends an email via real SMTP (e.g. Gmail SMTP with TLS).
    Performs validation, TLS security context setup, and returns clear success/error status.
    Never pretends success if email was not accepted by the SMTP server.
    """
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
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

    # Guard against unconfigured credentials
    if not mail_username or not mail_password:
        err_msg = (
            "Gmail SMTP is not configured in .env. "
            "Please configure MAIL_USERNAME and MAIL_PASSWORD (16-character Google App Password)."
        )
        logger.error(err_msg)
        return False, err_msg

    # Sanitize password: strip internal spaces often copied from Google App Password UI
    sanitized_password = mail_password.replace(" ", "")

    try:
        msg = MIMEMultipart("mixed")
        msg["Subject"] = subject
        msg["From"] = f"MediTrust Healthcare <{sender_email}>"
        msg["To"] = to_email

        alt_part = MIMEMultipart("alternative")
        if body_text:
            alt_part.attach(MIMEText(body_text, "plain", "utf-8"))
        alt_part.attach(MIMEText(body_html, "html", "utf-8"))
        msg.attach(alt_part)

        # Attach PDF or other files if provided
        if attachment_path and os.path.exists(attachment_path):
            with open(attachment_path, "rb") as file_handle:
                attachment = MIMEApplication(file_handle.read(), _subtype="pdf")
                filename = attachment_filename or os.path.basename(attachment_path)
                attachment.add_header("Content-Disposition", "attachment", filename=filename)
                msg.attach(attachment)

        # Connect with TLS on port 587
        context = ssl.create_default_context()
        with smtplib.SMTP(mail_server, mail_port, timeout=15) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(mail_username, sanitized_password)
            server.send_message(msg)

        logger.info(f"Email successfully delivered to {to_email}")
        return True, "Email delivered successfully to your inbox."

    except smtplib.SMTPAuthenticationError as auth_err:
        err_msg = (
            "Gmail SMTP Authentication Failed. "
            "Ensure 2-Step Verification is active on your Google account and you are using a generated 16-character App Password."
        )
        logger.error(f"{err_msg}: {auth_err}")
        return False, err_msg

    except (smtplib.SMTPConnectError, socket.timeout) as net_err:
        err_msg = f"Unable to connect to Gmail SMTP server ({mail_server}:{mail_port}). Please verify internet connection."
        logger.error(f"{err_msg}: {net_err}")
        return False, err_msg

    except Exception as exc:
        err_msg = f"Failed to send email via SMTP: {str(exc)}"
        logger.exception(err_msg)
        return False, err_msg


def send_otp_email(to_email, otp_code, username="Patient"):
    """
    Format and send a branded 2FA verification email for sign-in.
    """
    subject = f"Your MediTrust 2-Step Verification Code: {otp_code}"

    body_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f1f5f9; margin: 0; padding: 24px; }}
            .container {{ max-width: 500px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 4px 12px rgba(0,0,0,0.06); }}
            .header {{ background: linear-gradient(135deg, #087E75, #0a9388); padding: 28px; text-align: center; color: #ffffff; }}
            .header h1 {{ margin: 0; font-size: 24px; font-weight: 700; letter-spacing: -0.5px; }}
            .content {{ padding: 32px 28px; color: #334155; line-height: 1.6; }}
            .otp-box {{ background: #f0fdfa; border: 2px dashed #087E75; border-radius: 10px; padding: 20px; text-align: center; margin: 24px 0; }}
            .otp-code {{ font-size: 36px; font-weight: 800; letter-spacing: 10px; color: #087E75; margin: 10px 0; font-family: monospace; }}
            .notice {{ background: #fff1f2; border-left: 4px solid #f43f5e; padding: 12px 16px; font-size: 13px; color: #9f1239; margin-top: 24px; border-radius: 4px; }}
            .footer {{ background: #f8fafc; padding: 18px; text-align: center; font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>MediTrust Healthcare</h1>
                <p style="margin: 6px 0 0; font-size: 13px; opacity: 0.95;">Two-Step Sign-In Verification</p>
            </div>
            <div class="content">
                <p>Hello <strong>{username}</strong>,</p>
                <p>A sign-in request was received for your MediTrust account. Use the one-time security code below to complete verification:</p>
                
                <div class="otp-box">
                    <div style="font-size: 12px; text-transform: uppercase; letter-spacing: 1px; color: #0f766e; font-weight: 700;">Security Code</div>
                    <div class="otp-code">{otp_code}</div>
                    <div style="font-size: 12px; color: #64748b;">Expires in 5 minutes</div>
                </div>

                <div class="notice">
                    🔒 <strong>Security Notice:</strong> MediTrust will never ask for your verification code. If you did not initiate this sign-in, please secure your account immediately.
                </div>
            </div>
            <div class="footer">
                © 2026 MediTrust Healthcare Platform · Medical Report Fraud Detection System
            </div>
        </div>
    </body>
    </html>
    """

    body_text = f"Hello {username},\n\nYour MediTrust 2-Step Verification Code is: {otp_code}\n\nThis code expires in 5 minutes.\nIf you did not request this code, please ignore this email."
    return send_email(to_email, subject, body_html, body_text=body_text)


def send_registration_otp_email(to_email, otp_code, username="New Patient"):
    """
    Format and send an account activation verification email to complete patient registration.
    """
    subject = f"Verify Your Email — MediTrust Account Activation: {otp_code}"

    body_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f1f5f9; margin: 0; padding: 24px; }}
            .container {{ max-width: 500px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 4px 12px rgba(0,0,0,0.06); }}
            .header {{ background: linear-gradient(135deg, #087E75, #0a9388); padding: 28px; text-align: center; color: #ffffff; }}
            .header h1 {{ margin: 0; font-size: 24px; font-weight: 700; letter-spacing: -0.5px; }}
            .content {{ padding: 32px 28px; color: #334155; line-height: 1.6; }}
            .otp-box {{ background: #f0fdfa; border: 2px dashed #087E75; border-radius: 10px; padding: 20px; text-align: center; margin: 24px 0; }}
            .otp-code {{ font-size: 36px; font-weight: 800; letter-spacing: 10px; color: #087E75; margin: 10px 0; font-family: monospace; }}
            .info-badge {{ background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 6px; padding: 12px; font-size: 13px; color: #1e40af; margin-top: 20px; }}
            .footer {{ background: #f8fafc; padding: 18px; text-align: center; font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>Welcome to MediTrust</h1>
                <p style="margin: 6px 0 0; font-size: 13px; opacity: 0.95;">Patient Account Registration</p>
            </div>
            <div class="content">
                <p>Hello <strong>{username}</strong>,</p>
                <p>Thank you for creating an account with MediTrust. To activate your account and verify your email address, please enter this 6-digit confirmation code:</p>
                
                <div class="otp-box">
                    <div style="font-size: 12px; text-transform: uppercase; letter-spacing: 1px; color: #0f766e; font-weight: 700;">Account Activation Code</div>
                    <div class="otp-code">{otp_code}</div>
                    <div style="font-size: 12px; color: #64748b;">Valid for 5 minutes</div>
                </div>

                <div class="info-badge">
                    ✓ Once verified, you will be able to access your personal dashboard, upload medical documents for AI fraud screening, and track your health vitals.
                </div>
            </div>
            <div class="footer">
                © 2026 MediTrust Healthcare Platform · Medical Report Fraud Detection System
            </div>
        </div>
    </body>
    </html>
    """

    body_text = f"Hello {username},\n\nThank you for creating your MediTrust account.\nYour Account Activation Code is: {otp_code}\n\nThis code expires in 5 minutes.\nEnter it on the verification page to activate your account."
    return send_email(to_email, subject, body_html, body_text=body_text)


def send_health_report_email(to_email, patient_name, pdf_path, report_period="All Time"):
    """
    Format and send the generated Health History PDF report directly to the patient's email.
    """
    subject = f"Your MediTrust Health History Report ({report_period})"

    body_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f8fafc; margin: 0; padding: 20px; }}
            .container {{ max-width: 540px; margin: 0 auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 12px; overflow: hidden; }}
            .header {{ background-color: #087E75; padding: 24px; text-align: center; color: #ffffff; }}
            .header h1 {{ margin: 0; font-size: 22px; font-weight: 700; }}
            .content {{ padding: 30px 25px; color: #334155; line-height: 1.6; }}
            .badge-box {{ background: #f0fdfa; border: 1px solid #ccfbf1; border-radius: 8px; padding: 14px; margin: 20px 0; }}
            .disclaimer {{ background: #fffbeb; border: 1px solid #fef3c7; border-radius: 8px; padding: 12px 14px; font-size: 12px; color: #92400e; margin-top: 20px; }}
            .footer {{ background: #f1f5f9; padding: 16px; text-align: center; font-size: 12px; color: #94a3b8; border-top: 1px solid #e2e8f0; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>MediTrust Healthcare</h1>
                <p style="margin: 5px 0 0; font-size: 13px; opacity: 0.9;">Confidential Health Information</p>
            </div>
            <div class="content">
                <p>Dear <strong>{patient_name}</strong>,</p>
                <p>As requested from your Personal Health Manager portal, your official Health History Report is attached to this email as a secure PDF document.</p>
                
                <div class="badge-box">
                    <div style="font-size: 13px; font-weight: 600; color: #0f766e;">Report Details:</div>
                    <ul style="margin: 8px 0 0; padding-left: 20px; font-size: 13px; color: #1e293b;">
                        <li><strong>Patient Name:</strong> {patient_name}</li>
                        <li><strong>Report Period:</strong> {report_period}</li>
                        <li><strong>Attachment:</strong> MediTrust_Health_Report.pdf</li>
                    </ul>
                </div>

                <div class="disclaimer">
                    ⚠ <strong>Medical Disclaimer:</strong> This report is generated from health metrics recorded in MediTrust. It is intended for personal health tracking and discussion with qualified healthcare professionals. It does not replace professional medical diagnosis.
                </div>
            </div>
            <div class="footer">
                © 2026 MediTrust Healthcare Platform. Confidential medical documentation.<br>
                Sent securely to your registered patient email address.
            </div>
        </div>
    </body>
    </html>
    """

    body_text = f"Dear {patient_name},\n\nPlease find attached your MediTrust Health History Report ({report_period}).\n\nConfidential Medical Documentation."

    return send_email(
        to_email,
        subject,
        body_html,
        body_text=body_text,
        attachment_path=pdf_path,
        attachment_filename="MediTrust_Health_Report.pdf"
    )
