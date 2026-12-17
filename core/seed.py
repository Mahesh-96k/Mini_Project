import logging
from core.extensions import db
from models.user import User

logger = logging.getLogger("meditrust.seed")


def seed_demo_users():
    """
    Seed default accounts for demonstration, evaluation, and role testing
    if the database is newly initialized.
    """
    demo_accounts = [
        {
            "username": "admin",
            "email": "admin@meditrust.local",
            "role": "admin",
            "full_name": "MediTrust System Administrator",
            "password": "Admin@12345",
            "hospital_name": "MediTrust Central",
        },
        {
            "username": "reviewer_dr_arun",
            "email": "reviewer@meditrust.local",
            "role": "reviewer",
            "full_name": "Dr. Arun Kumar (Forensic Auditor)",
            "password": "Reviewer@12345",
            "hospital_name": "State Medical Council",
        },
        {
            "username": "apollo_staff",
            "email": "apollo@meditrust.local",
            "role": "hospital_staff",
            "full_name": "Apollo Hospital Verification Desk",
            "password": "Hospital@12345",
            "hospital_name": "Apollo Hospital",
        },
        {
            "username": "lalpath_qc",
            "email": "lalpath@meditrust.local",
            "role": "lab_staff",
            "full_name": "Dr. Lal PathLabs QC Team",
            "password": "Labstaff@12345",
            "hospital_name": "Dr. Lal PathLabs",
        },
        {
            "username": "mahesh_patient",
            "email": "ingalemahesh45@gmail.com",
            "role": "patient",
            "full_name": "Mahesh Ingale",
            "password": "Patient@12345",
            "hospital_name": None,
        },
    ]

    seeded_count = 0
    for acc in demo_accounts:
        existing = User.query.filter_by(username=acc["username"]).first()
        if not existing:
            user = User(
                username=acc["username"],
                email=acc["email"],
                role=acc["role"],
                full_name=acc["full_name"],
                hospital_name=acc["hospital_name"],
                is_active=True,  # Demo accounts are pre-activated for instant evaluation
            )
            user.set_password(acc["password"])
            db.session.add(user)
            seeded_count += 1

    if seeded_count > 0:
        db.session.commit()
        logger.info(f"Seeded {seeded_count} demo user accounts successfully.")
