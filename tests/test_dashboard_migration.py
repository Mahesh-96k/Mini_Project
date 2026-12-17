import os
import sys
import shutil
import sqlite3
import tempfile
import unittest

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)

from core.migrations import run_dashboard_migrations


class DashboardMigrationTestCase(unittest.TestCase):
    def setUp(self):
        # Create a temporary database file
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_legacy.db")

        # Set up a legacy-schema database without the new dashboard columns
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()

        # Legacy medical_documents without internal_reference, created_at, report_number
        c.execute("""
            CREATE TABLE medical_documents (
                document_id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER,
                original_filename TEXT,
                stored_filename TEXT,
                upload_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                file_hash TEXT,
                verification_status TEXT DEFAULT 'pending'
            )
        """)

        # Insert sample legacy document records
        c.execute("""
            INSERT INTO medical_documents (document_id, patient_id, original_filename, stored_filename, upload_timestamp, file_hash)
            VALUES (1, 1, 'lab_test.pdf', 'stored_01.pdf', '2026-05-10 10:00:00', 'hash123')
        """)
        c.execute("""
            INSERT INTO medical_documents (document_id, patient_id, original_filename, stored_filename, upload_timestamp, file_hash)
            VALUES (2, 1, 'cbc_report.pdf', 'stored_02.pdf', '2026-06-15 14:30:00', 'hash456')
        """)

        # Legacy health_measurements without ended_at, awake_minutes
        c.execute("""
            CREATE TABLE health_measurements (
                measurement_id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER,
                measurement_type TEXT,
                value REAL,
                recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        c.execute("""
            INSERT INTO health_measurements (patient_id, measurement_type, value)
            VALUES (1, 'sleep_duration', 7.5)
        """)

        # Legacy analysis_results without extracted_data, findings
        c.execute("""
            CREATE TABLE analysis_results (
                analysis_id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER,
                risk_score REAL,
                risk_level TEXT
            )
        """)
        c.execute("""
            INSERT INTO analysis_results (document_id, risk_score, risk_level)
            VALUES (1, 15.0, 'low')
        """)

        # Legacy users without hospital_id
        c.execute("""
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT,
                email TEXT,
                role TEXT
            )
        """)
        c.execute("""
            INSERT INTO users (username, email, role)
            VALUES ('doctor1', 'doc@hospital.org', 'hospital')
        """)

        conn.commit()
        conn.close()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_migration_adds_missing_columns_and_backfills(self):
        # Run migration on legacy DB
        run_dashboard_migrations(self.db_path)

        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()

        # Check medical_documents columns
        doc_cols = [col[1] for col in c.execute("PRAGMA table_info(medical_documents)").fetchall()]
        self.assertIn("internal_reference", doc_cols)
        self.assertIn("created_at", doc_cols)
        self.assertIn("report_number", doc_cols)
        self.assertIn("stored_file_name", doc_cols)
        self.assertIn("file_sha256", doc_cols)

        # Check backfill values for internal_reference
        docs = c.execute("SELECT document_id, internal_reference, stored_file_name, file_sha256 FROM medical_documents ORDER BY document_id").fetchall()
        self.assertEqual(len(docs), 2)
        self.assertEqual(docs[0][1], "DOC-2026-000001")
        self.assertEqual(docs[1][1], "DOC-2026-000002")
        self.assertEqual(docs[0][2], "stored_01.pdf")
        self.assertEqual(docs[0][3], "hash123")

        # Check health_measurements columns
        health_cols = [col[1] for col in c.execute("PRAGMA table_info(health_measurements)").fetchall()]
        self.assertIn("ended_at", health_cols)
        self.assertIn("awake_minutes", health_cols)

        # Check analysis_results columns
        analysis_cols = [col[1] for col in c.execute("PRAGMA table_info(analysis_results)").fetchall()]
        self.assertIn("extracted_data", analysis_cols)
        self.assertIn("findings", analysis_cols)

        # Check hospitals and access_requests tables created
        tables = [t[0] for t in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        self.assertIn("hospitals", tables)
        self.assertIn("access_requests", tables)

        conn.close()

    def test_migration_is_idempotent(self):
        # Running migration twice does not crash or corrupt schema
        run_dashboard_migrations(self.db_path)
        run_dashboard_migrations(self.db_path)

        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        count = c.execute("SELECT COUNT(*) FROM medical_documents").fetchone()[0]
        self.assertEqual(count, 2)
        conn.close()


if __name__ == "__main__":
    unittest.main()
