from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from core.extensions import db


class User(db.Model):
    __tablename__ = "users"

    user_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    username = db.Column(db.String(100), unique=True, nullable=False, index=True)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(50), nullable=False, default="patient")
    full_name = db.Column(db.String(150), nullable=False)
    hospital_name = db.Column(db.String(150), nullable=True)
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    last_login_at = db.Column(db.DateTime, nullable=True)
    failed_login_attempts = db.Column(db.Integer, default=0, nullable=False)
    lockout_until = db.Column(db.DateTime, nullable=True)

    # Relationships
    otps = db.relationship("EmailOTP", backref="user", cascade="all, delete-orphan", lazy="dynamic")
    activities = db.relationship("LoginActivity", backref="user", lazy="dynamic")
    audit_logs = db.relationship("AuditTrailLog", backref="user", lazy="dynamic")

    VALID_ROLES = ["admin", "reviewer", "hospital_staff", "lab_staff", "patient"]

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        if not self.password_hash or not password:
            return False
        return check_password_hash(self.password_hash, password)

    def has_role(self, *roles) -> bool:
        return self.role in roles or self.role == "admin"

    def to_dict(self):
        return {
            "user_id": self.user_id,
            "username": self.username,
            "email": self.email,
            "role": self.role,
            "full_name": self.full_name,
            "hospital_name": self.hospital_name,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_login_at": self.last_login_at.isoformat() if self.last_login_at else None,
        }

    def __repr__(self):
        return f"<User {self.username} [{self.role}]>"


class EmailOTP(db.Model):
    __tablename__ = "email_otps"

    otp_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    otp_code = db.Column(db.String(6), nullable=False)
    purpose = db.Column(db.String(30), nullable=False, default="login")  # 'login', 'registration', 'password_reset'
    expires_at = db.Column(db.DateTime, nullable=False)
    is_used = db.Column(db.Boolean, default=False, nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def __repr__(self):
        return f"<EmailOTP user_id={self.user_id} purpose={self.purpose} is_used={self.is_used}>"


class LoginActivity(db.Model):
    __tablename__ = "login_activities"

    activity_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    username_attempted = db.Column(db.String(100), nullable=False)
    ip_address = db.Column(db.String(45), nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(30), nullable=False)  # 'success', 'failed_password', 'failed_otp', 'inactive_account', 'locked_out'
    timestamp = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def __repr__(self):
        return f"<LoginActivity {self.username_attempted} {self.status} at {self.timestamp}>"


class AuditTrailLog(db.Model):
    __tablename__ = "audit_trail_logs"

    log_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    action_type = db.Column(db.String(60), nullable=False)
    details = db.Column(db.Text, nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def __repr__(self):
        return f"<AuditTrailLog {self.action_type} user_id={self.user_id}>"


class APIToken(db.Model):
    """Stores hashed bearer / X-API-Key credentials for stateless API authentication."""

    __tablename__ = "api_tokens"

    token_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    token_name = db.Column(db.String(100), nullable=False)
    token_prefix = db.Column(db.String(20), nullable=False)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    scopes = db.Column(db.String(255), nullable=False, default="read")
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=True)
    last_used_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship("User", backref=db.backref("api_tokens", cascade="all, delete-orphan", lazy="dynamic"))

    def to_dict(self):
        return {
            "token_id": self.token_id,
            "user_id": self.user_id,
            "token_name": self.token_name,
            "token_prefix": self.token_prefix,
            "scopes": [s.strip() for s in (self.scopes or "").split(",") if s.strip()],
            "is_active": self.is_active,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class EncryptedMedicalRecord(db.Model):
    """Encrypted at-rest storage vault for sensitive patient medical text and PHI metadata."""

    __tablename__ = "encrypted_medical_records"

    vault_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    document_id = db.Column(db.Integer, db.ForeignKey("medical_documents.document_id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=True, index=True)
    encrypted_payload = db.Column(db.Text, nullable=False)
    payload_sha256 = db.Column(db.String(64), nullable=False)
    encryption_scheme = db.Column(db.String(64), nullable=False, default="Fernet-AES128-HMAC-SHA256")
    file_encrypted_at_rest = db.Column(db.Boolean, default=False, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
