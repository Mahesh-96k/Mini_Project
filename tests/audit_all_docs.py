import sys
sys.path.insert(0, r"C:\Users\Dell\Desktop\vscode\Mini_Project")
from app import app
from models.document import MedicalDocument, ExtractedField, DuplicateRecord, TamperRecord

with app.app_context():
    docs = MedicalDocument.query.order_by(MedicalDocument.document_id.asc()).all()
    print(f"=== AUDITING ALL {len(docs)} DOCUMENTS IN DATABASE ===")
    for d in docs:
        fields = ExtractedField.query.filter_by(document_id=d.document_id).all()
        demog = {f.field_name: f.extracted_value for f in fields if f.field_category != 'all_tests' and f.extracted_value}
        tests = [f for f in fields if f.field_category == 'all_tests']
        lab_tests = [f for f in fields if f.field_category == 'lab_test' and f.extracted_value]
        dups = DuplicateRecord.query.filter_by(document_id=d.document_id).all()
        tampers = TamperRecord.query.filter_by(document_id=d.document_id).all()

        print(f"\n--- Doc #{d.document_id}: {d.original_filename} ---")
        print(f"  Method: {d.ocr_method} | Status: {d.processing_status} | Conf: {d.average_confidence}")
        print(f"  Patient in DB: ID {d.patient_id} (PID: {d.patient.global_pid if d.patient else 'None'}, Name: {d.patient.full_name if d.patient else 'None'})")
        print(f"  Extracted Demographics: {demog}")
        print(f"  Standard Lab Tests Extracted: {len(lab_tests)} | Dynamic all_tests Count: {len(tests)}")
        if tests:
            print(f"    Sample Tests: {[t.field_label + '=' + t.extracted_value for t in tests[:5]]}")
        print(f"  Duplicates: {len(dups)} | Tamper Records: {len(tampers)} | Risk: {d.tamper_risk_level} ({d.tamper_risk_score}/100)")
