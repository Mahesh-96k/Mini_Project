import os
import sys
import json

BASE_DIR = r"C:\Users\Dell\Desktop\vscode\Mini_Project"
sys.path.insert(0, BASE_DIR)

from app import app
from core.extensions import db
from models.user import User
from models.patient import Patient

client = app.test_client()

roles = {
    "patient": {"role": "patient", "user_id": 5, "username": "mahesh_patient", "full_name": "Mahesh Ingale"},
    "admin": {"role": "admin", "user_id": 1, "username": "admin", "full_name": "MediTrust Administrator"},
    "reviewer": {"role": "reviewer", "user_id": 2, "username": "reviewer_dr_arun", "full_name": "Dr. Arun Kumar"},
    "hospital_staff": {"role": "hospital_staff", "user_id": 3, "username": "apollo_staff", "full_name": "Apollo Staff"},
    "lab_staff": {"role": "lab_staff", "user_id": 4, "username": "lalpath_qc", "full_name": "LalPath QC"},
}

routes_to_test = [
    ("/dashboard", "GET"),
    ("/my-analyses", "GET"),
    ("/my-documents", "GET"),
    ("/health-manager", "GET"),
    ("/health-manager/blood-sugar", "GET"),
    ("/health-manager/blood-pressure", "GET"),
    ("/health-manager/heart-rate", "GET"),
    ("/health-manager/weight", "GET"),
    ("/health-manager/sleep", "GET"),
    ("/health-manager/temperature", "GET"),
    ("/api/dashboard/stats", "GET"),
    ("/admin/dashboard", "GET"),
    ("/reviewer/dashboard", "GET"),
    ("/hospital/dashboard", "GET"),
    ("/lab/dashboard", "GET"),
]

with app.app_context():
    # Make sure demo users exist
    from core.seed import seed_demo_users
    seed_demo_users()

print(f"{'Role':<15} {'Route':<35} {'Status':<8} {'Error/Note'}")
print("-" * 80)

for role_name, sess_data in roles.items():
    with client.session_transaction() as sess:
        sess.clear()
        for k, v in sess_data.items():
            sess[k] = v

    for route, method in routes_to_test:
        try:
            res = client.get(route, follow_redirects=False)
            status = res.status_code
            note = ""
            if status >= 400:
                note = f"Error: {res.data[:60].decode('utf-8', errors='ignore')}"
            print(f"{role_name:<15} {route:<35} {status:<8} {note}")
        except Exception as e:
            print(f"{role_name:<15} {route:<35} {'EXC':<8} {type(e).__name__}: {e}")
