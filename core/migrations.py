import os
import sqlite3
import logging
from datetime import datetime

logger = logging.getLogger("meditrust.migrations")


def get_default_db_path():
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    return os.path.join(base_dir, "meditrust.db")


def run_dashboard_migrations(db_path=None):
    """
    Safe, idempotent startup migration for dashboard, my-analyses, and health-manager.
    Adds missing columns, backfills references, creates missing lookup tables,
    and never drops any existing data.
    """
    if db_path is None:
        db_path = get_default_db_path()

    if not os.path.exists(db_path):
        logger.warning(f"Database file not found at {db_path}; skipping migration.")
        return False

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    try:
        # Helper to get existing columns for a table
        def get_columns(table_name):
            try:
                cols = cur.execute(f"PRAGMA table_info({table_name})").fetchall()
                return [c[1].lower() for c in cols]
            except Exception:
                return []

        # Helper to check if a table exists
        def table_exists(table_name):
            res = cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (table_name,),
            ).fetchone()
            return res is not None

        # ---------------------------------------------------------
        # 1. MEDICAL_DOCUMENTS table columns
        # ---------------------------------------------------------
        if table_exists("medical_documents"):
            doc_cols = get_columns("medical_documents")

            if "internal_reference" not in doc_cols:
                logger.info("Adding column 'internal_reference' to medical_documents")
                cur.execute("ALTER TABLE medical_documents ADD COLUMN internal_reference TEXT")

            if "created_at" not in doc_cols:
                logger.info("Adding column 'created_at' to medical_documents")
                cur.execute("ALTER TABLE medical_documents ADD COLUMN created_at TIMESTAMP")

            if "report_number" not in doc_cols:
                logger.info("Adding column 'report_number' to medical_documents")
                cur.execute("ALTER TABLE medical_documents ADD COLUMN report_number TEXT")

            if "report_date" not in doc_cols:
                logger.info("Adding column 'report_date' to medical_documents")
                cur.execute("ALTER TABLE medical_documents ADD COLUMN report_date TEXT")

            if "stored_file_name" not in doc_cols:
                logger.info("Adding column 'stored_file_name' to medical_documents")
                cur.execute("ALTER TABLE medical_documents ADD COLUMN stored_file_name TEXT")

            if "file_sha256" not in doc_cols:
                logger.info("Adding column 'file_sha256' to medical_documents")
                cur.execute("ALTER TABLE medical_documents ADD COLUMN file_sha256 TEXT")

            if "uploaded_by" not in doc_cols:
                logger.info("Adding column 'uploaded_by' to medical_documents")
                cur.execute("ALTER TABLE medical_documents ADD COLUMN uploaded_by INTEGER")

            if "hospital_id" not in doc_cols:
                logger.info("Adding column 'hospital_id' to medical_documents")
                cur.execute("ALTER TABLE medical_documents ADD COLUMN hospital_id INTEGER")

            # Re-fetch existing column names after additions
            current_doc_cols = {c[1] for c in cur.execute("PRAGMA table_info(medical_documents)").fetchall()}

            # Safely build select query with available columns
            select_cols = ["document_id"]
            for col_name in ["upload_timestamp", "internal_reference", "stored_filename", "created_at", "sha256_hash", "file_hash", "uploader_id"]:
                if col_name in current_doc_cols:
                    select_cols.append(col_name)
                else:
                    select_cols.append(f"NULL AS {col_name}")

            docs = cur.execute(f"SELECT {', '.join(select_cols)} FROM medical_documents").fetchall()

            for doc_id, up_ts, int_ref, s_fname, cr_at, s_hash, f_hash, up_id in docs:
                updates = []
                params = []

                # Backfill internal_reference
                if not int_ref:
                    year_val = "2026"
                    if up_ts:
                        try:
                            year_val = str(up_ts)[:4]
                        except Exception:
                            year_val = "2026"
                    new_ref = f"DOC-{year_val}-{doc_id:06d}"
                    updates.append("internal_reference = ?")
                    params.append(new_ref)

                # Backfill created_at
                if not cr_at and up_ts:
                    updates.append("created_at = ?")
                    params.append(up_ts)

                # Backfill stored_file_name
                if s_fname:
                    updates.append("stored_file_name = ?")
                    params.append(s_fname)

                # Backfill file_sha256
                hash_val = s_hash or f_hash
                if hash_val:
                    updates.append("file_sha256 = ?")
                    params.append(hash_val)

                # Backfill uploaded_by
                if up_id:
                    updates.append("uploaded_by = ?")
                    params.append(up_id)

                if updates:
                    params.append(doc_id)
                    q = f"UPDATE medical_documents SET {', '.join(updates)} WHERE document_id = ?"
                    cur.execute(q, params)

        # ---------------------------------------------------------
        # 2. ANALYSIS_RESULTS table columns
        # ---------------------------------------------------------
        if table_exists("analysis_results"):
            ar_cols = get_columns("analysis_results")

            if "internal_reference" not in ar_cols:
                logger.info("Adding column 'internal_reference' to analysis_results")
                cur.execute("ALTER TABLE analysis_results ADD COLUMN internal_reference TEXT")

            if "extracted_data" not in ar_cols:
                logger.info("Adding column 'extracted_data' to analysis_results")
                cur.execute("ALTER TABLE analysis_results ADD COLUMN extracted_data TEXT")

            if "findings" not in ar_cols:
                logger.info("Adding column 'findings' to analysis_results")
                cur.execute("ALTER TABLE analysis_results ADD COLUMN findings TEXT")

            # Backfill analysis_results.internal_reference from medical_documents
            cur.execute("""
                UPDATE analysis_results
                SET internal_reference = (
                    SELECT m.internal_reference
                    FROM medical_documents m
                    WHERE m.document_id = analysis_results.document_id
                )
                WHERE internal_reference IS NULL OR internal_reference = ''
            """)

        # ---------------------------------------------------------
        # 3. HEALTH_MEASUREMENTS table columns
        # ---------------------------------------------------------
        if table_exists("health_measurements"):
            hm_cols = get_columns("health_measurements")

            if "ended_at" not in hm_cols:
                logger.info("Adding column 'ended_at' to health_measurements")
                cur.execute("ALTER TABLE health_measurements ADD COLUMN ended_at TIMESTAMP")

            if "awake_minutes" not in hm_cols:
                logger.info("Adding column 'awake_minutes' to health_measurements")
                cur.execute("ALTER TABLE health_measurements ADD COLUMN awake_minutes INTEGER DEFAULT 0")

        # ---------------------------------------------------------
        # 4. USERS table columns
        # ---------------------------------------------------------
        if table_exists("users"):
            user_cols = get_columns("users")

            if "hospital_id" not in user_cols:
                logger.info("Adding column 'hospital_id' to users")
                cur.execute("ALTER TABLE users ADD COLUMN hospital_id INTEGER")

        # ---------------------------------------------------------
        # 5. HOSPITALS table
        # ---------------------------------------------------------
        cur.execute("""
            CREATE TABLE IF NOT EXISTS hospitals (
                hospital_id INTEGER PRIMARY KEY AUTOINCREMENT,
                hospital_name VARCHAR(150) NOT NULL,
                city VARCHAR(100),
                district VARCHAR(100),
                state VARCHAR(100),
                is_demo BOOLEAN DEFAULT 1,
                is_approved BOOLEAN DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Seed default demo hospitals if empty
        hosp_count = cur.execute("SELECT COUNT(*) FROM hospitals").fetchone()[0]
        if hosp_count == 0:
            demo_hospitals = [
                ("Apollo Hospital Central", "Bangalore", "Bangalore Urban", "Karnataka", 1, 1),
                ("Fortis Multi-Specialty Hospital", "Mumbai", "Mumbai City", "Maharashtra", 1, 1),
                ("Manipal Healthcare Institute", "Delhi", "New Delhi", "Delhi", 1, 1),
            ]
            cur.executemany("""
                INSERT INTO hospitals (hospital_name, city, district, state, is_demo, is_approved)
                VALUES (?, ?, ?, ?, ?, ?)
            """, demo_hospitals)

        # ---------------------------------------------------------
        # 6. ACCESS_REQUESTS table
        # ---------------------------------------------------------
        cur.execute("""
            CREATE TABLE IF NOT EXISTS access_requests (
                request_id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER NOT NULL,
                document_id INTEGER NOT NULL,
                hospital_id INTEGER NOT NULL,
                status VARCHAR(30) DEFAULT 'pending',
                requested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP,
                decided_at TIMESTAMP
            )
        """)

        # ---------------------------------------------------------
        # 7. INSURANCE_CLAIMS extended linkage columns
        # ---------------------------------------------------------
        if table_exists("insurance_claims"):
            claim_cols = get_columns("insurance_claims")
            if "prescription_document_id" not in claim_cols:
                cur.execute("ALTER TABLE insurance_claims ADD COLUMN prescription_document_id INTEGER")
            if "lab_document_id" not in claim_cols:
                cur.execute("ALTER TABLE insurance_claims ADD COLUMN lab_document_id INTEGER")
            if "findings_json" not in claim_cols:
                cur.execute("ALTER TABLE insurance_claims ADD COLUMN findings_json TEXT")

        conn.commit()
        logger.info("Dashboard database migrations completed successfully.")
        return True

    except Exception as exc:
        conn.rollback()
        logger.exception(f"Migration error: {exc}")
        raise exc
    finally:
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_dashboard_migrations()
    print("Migration executed successfully.")
