import sys
sys.path.insert(0, r"C:\Users\Dell\Desktop\vscode\Mini_Project")
from document_extractor import extract_pdf_text

pdf_path = r"C:\Users\Dell\Desktop\vscode\Mini_Project\private_uploads\0192e97f55714873830d2814d1a174cc_Cardio-Sample-Report.pdf"
pages = extract_pdf_text(pdf_path)
for p in pages:
    print(f"=== PAGE {p['page']} ({len(p['text'])} chars) ===")
    print(p['text'])
