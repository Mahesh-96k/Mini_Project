from pathlib import Path
import os
import pymupdf
import pytesseract
from PIL import Image

# Tesseract installation on Windows
pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS.union({".pdf"})


def extract_document_text(file_path):
    """
    Extract text from PDF pages or direct images (PNG, JPG, JPEG, WEBP, etc.).
    Uses PyMuPDF with Tesseract OCR fallback for PDFs, and direct Tesseract OCR for images.
    """
    path = Path(file_path)

    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported file extension '{ext}'. Accepted formats are PDF, PNG, JPG, JPEG, and WEBP."
        )

    extracted_pages = []

    # CASE 1: DIRECT IMAGE EXTRACTION (Screenshots, Scans, Camera Photos)
    if ext in IMAGE_EXTENSIONS:
        try:
            with Image.open(path) as image:
                # Convert palette, RGBA, or CMYK to RGB
                if image.mode not in ("RGB", "L"):
                    image = image.convert("RGB")

                # Upscale small images for significantly clearer OCR
                w, h = image.size
                if w < 1600 or h < 1600:
                    scale = max(2.0, min(3.0, 2000.0 / max(w, h)))
                    new_size = (int(w * scale), int(h * scale))
                    image = image.resize(new_size, Image.Resampling.BICUBIC)

                text = pytesseract.image_to_string(
                    image,
                    lang="eng",
                ).strip()

                method = f"Tesseract OCR ({ext.upper().replace('.', '')})"

                extracted_pages.append({
                    "page": 1,
                    "text": text,
                    "method": method,
                    "needs_review": not bool(text),
                })
        except Exception as error:
            extracted_pages.append({
                "page": 1,
                "text": "",
                "method": f"OCR Error: {error}",
                "needs_review": True,
            })

        return extracted_pages

    # CASE 2: PDF DOCUMENT EXTRACTION
    with pymupdf.open(path) as pdf:
        for page_number, page in enumerate(pdf, start=1):
            text = page.get_text("text").strip()
            method = "PyMuPDF"

            # Fall back to OCR when no embedded text is available on the PDF page.
            if not text:
                pix = page.get_pixmap(
                    matrix=pymupdf.Matrix(2, 2),
                    alpha=False,
                )

                image = Image.frombytes(
                    "RGB",
                    [pix.width, pix.height],
                    pix.samples,
                )

                text = pytesseract.image_to_string(
                    image,
                    lang="eng",
                ).strip()

                method = "Tesseract OCR"

            extracted_pages.append({
                "page": page_number,
                "text": text,
                "method": method,
                "needs_review": not bool(text),
            })

    return extracted_pages


# Backward-compatible alias
extract_pdf_text = extract_document_text


if __name__ == "__main__":
    file_path = input("Enter the path to a PDF or Image: ").strip().strip('"')

    try:
        pages = extract_document_text(file_path)

        for page in pages:
            print(f"\n--- Page {page['page']} ({page['method']}) ---")

            if page["text"]:
                print(page["text"])
            else:
                print("No text extracted. Manual review required.")

            if page["needs_review"]:
                print("WARNING: This page needs manual review.")

    except Exception as error:
        print("Extraction failed:", error)
