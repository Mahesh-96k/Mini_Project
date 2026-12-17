import sys
sys.path.insert(0, r"C:\Users\Dell\Desktop\vscode\Mini_Project")
from app import app
from models.user import User

print("=== TESTING TARGET ROUTES IN FLASK TEST CLIENT ===")

with app.test_client() as client:
    # 1. Test as Admin (User 1)
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role'] = 'admin'

    endpoints = [
        ('/documents', 'Medical Document Archive'),
        ('/tampering/', 'Tampering Detection Module (List/Root)'),
        ('/tampering/23', 'Tampering Detection for Doc 23'),
        ('/documents/23/extraction', 'Document Extraction Page for Doc 23'),
        ('/my-analyses', 'Analysis History'),
    ]

    print("\n--- Testing as ADMIN ---")
    for url, desc in endpoints:
        res = client.get(url, follow_redirects=True)
        print(f"[{res.status_code}] {url} -> {desc}")
        if res.status_code != 200:
            print(f"  Error details: {res.get_data(as_text=True)[:200]}")

    # 2. Test as Patient (User 6 - ramesh96k)
    with client.session_transaction() as sess:
        sess['user_id'] = 6
        sess['username'] = 'ramesh96k'
        sess['role'] = 'patient'

    print("\n--- Testing as PATIENT (ramesh96k) ---")
    for url, desc in endpoints:
        res = client.get(url, follow_redirects=True)
        print(f"[{res.status_code}] {url} -> {desc}")
        if res.status_code != 200:
            print(f"  Error details: {res.get_data(as_text=True)[:200]}")
