from datetime import datetime
from core.extensions import db


class Patient(db.Model):
    __tablename__ = "patients"

    patient_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True, unique=True)
    global_pid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(150), nullable=False)
    date_of_birth = db.Column(db.Date, nullable=True)
    gender = db.Column(db.String(20), nullable=True)  # 'Male', 'Female', 'Other'
    blood_group = db.Column(db.String(10), nullable=True)  # 'A+', 'B+', 'O+', etc.
    phone = db.Column(db.String(30), nullable=True)
    allergies = db.Column(db.Text, nullable=True)
    chronic_conditions = db.Column(db.Text, nullable=True)
    emergency_contact = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Relationships
    documents = db.relationship("MedicalDocument", backref="patient", lazy="dynamic", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "patient_id": self.patient_id,
            "user_id": self.user_id,
            "global_pid": self.global_pid,
            "full_name": self.full_name,
            "date_of_birth": self.date_of_birth.isoformat() if self.date_of_birth else None,
            "gender": self.gender,
            "blood_group": self.blood_group,
            "phone": self.phone,
            "allergies": self.allergies,
            "chronic_conditions": self.chronic_conditions,
            "emergency_contact": self.emergency_contact,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f"<Patient {self.global_pid}: {self.full_name}>"
