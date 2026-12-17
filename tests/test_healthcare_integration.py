import os
import sys
import unittest
from datetime import date, datetime

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask
from core.extensions import db
from models.user import User, AuditTrailLog
from models.patient import Patient
from models.document import MedicalDocument, ExtractedField
from models.healthcare_integration import ExternalSystemConnector, HealthcareExchangeRecord
from routes.auth_routes import auth_bp
from routes.document_routes import doc_bp
from routes.consent_routes import consent_bp
from routes.fhir_routes import fhir_bp
from routes.abha_routes import abha_bp
from routes.registry_routes import registry_bp
from routes.terminology_routes import terminology_bp
from routes.integration_routes import integration_bp
from services.consent_service import consent_service


class HealthcareIntegrationTestCase(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.join(PROJECT_ROOT, "templates")
        static_dir = os.path.join(PROJECT_ROOT, "static")
        self.app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)
        self.app.config["TESTING"] = True
        self.app.config["SECRET_KEY"] = "integration-test-secret-key"
        self.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
        self.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

        db.init_app(self.app)
        self.app.register_blueprint(auth_bp, url_prefix="/auth")
        self.app.register_blueprint(doc_bp)
        self.app.register_blueprint(consent_bp)
        self.app.register_blueprint(fhir_bp)
        self.app.register_blueprint(abha_bp)
        self.app.register_blueprint(registry_bp)
        self.app.register_blueprint(terminology_bp)
        self.app.register_blueprint(integration_bp)

        @self.app.route("/")
        @self.app.route("/analytics")
        def home():
            return "Home"

        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            u_hosp = User(username="hosp_int", email="hosp_int@test.org", full_name="HIS Officer", role="hospital_staff", is_active=True)
            u_hosp.set_password("Pass1234!")
            u_lab = User(username="lab_int", email="lab_int@test.org", full_name="LIMS Officer", role="lab_staff", is_active=True)
            u_lab.set_password("Pass1234!")
            u_pat1 = User(username="pat1_int", email="pat1@test.org", full_name="Rahul Sharma", role="patient", is_active=True)
            u_pat1.set_password("Pass1234!")
            u_pat2 = User(username="pat2_int", email="pat2@test.org", full_name="Other Patient", role="patient", is_active=True)
            u_pat2.set_password("Pass1234!")
            db.session.add_all([u_hosp, u_lab, u_pat1, u_pat2])
            db.session.flush()

            pat = Patient(
                user_id=u_pat1.user_id,
                global_pid="MT-P-INT01",
                full_name="Rahul Sharma",
                date_of_birth=date(1985, 4, 12),
                gender="male",
            )
            pat2 = Patient(
                user_id=u_pat2.user_id,
                global_pid="MT-P-INT02",
                full_name="Other Patient",
            )
            db.session.add_all([pat, pat2])
            db.session.commit()

            self.hosp_id = u_hosp.user_id
            self.lab_id = u_lab.user_id
            self.pat1_user_id = u_pat1.user_id
            self.pat2_user_id = u_pat2.user_id
            self.patient_id = pat.patient_id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_01_his_lims_ehr_and_exchange_end_to_end(self):
        # 1. Connectors endpoint & RBAC on cockpit
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat1_user_id
            sess["role"] = "patient"
        self.assertEqual(self.client.get("/integrations/dashboard").status_code, 302)

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.hosp_id
            sess["role"] = "hospital_staff"
        resp_dash = self.client.get("/integrations/dashboard")
        self.assertEqual(resp_dash.status_code, 200)
        self.assertIn("Advanced Healthcare Integration Cockpit (Module 16)", resp_dash.get_data(as_text=True))

        # 2. HIS Inbound & Outbound Sync
        resp_his_in = self.client.post("/integrations/api/his/sync", json={
            "patient_id": self.patient_id,
            "direction": "INBOUND",
            "hospital_name": "Apollo Care Hospital",
            "rohini_id": "ROHINI-400001",
            "doctor_name": "Dr. Rajesh Gupta",
            "diagnosis": "Type 2 Diabetes Mellitus",
            "encounter_id": "HIS-2026-1001",
        })
        self.assertEqual(resp_his_in.status_code, 200)
        his_json = resp_his_in.get_json()
        self.assertTrue(his_json["success"])
        self.assertTrue(his_json["summary"]["registry_verified"])
        his_doc_id = his_json["document_id"]

        resp_his_out = self.client.post("/integrations/api/his/sync", json={
            "patient_id": self.patient_id,
            "direction": "OUTBOUND",
            "document_id": his_doc_id,
        })
        self.assertEqual(resp_his_out.status_code, 200)
        self.assertEqual(resp_his_out.get_json()["fhir_bundle"]["resourceType"], "Bundle")

        # 3. LIMS Inbound & Outbound Sync (switch to lab_staff)
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.lab_id
            sess["role"] = "lab_staff"

        resp_lims_in = self.client.post("/integrations/api/lims/sync", json={
            "patient_id": self.patient_id,
            "direction": "INBOUND",
            "lab_name": "Apex Diagnostic Center",
            "accession_id": "LIMS-ACC-5501",
            "observations": [
                {"field_name": "hba1c", "label": "HbA1c", "value": "6.8", "unit": "%", "reference_range": "< 5.7"},
            ],
        })
        self.assertEqual(resp_lims_in.status_code, 200)
        lims_json = resp_lims_in.get_json()
        self.assertTrue(lims_json["success"])
        lims_doc_id = lims_json["document_id"]

        resp_lims_out = self.client.post("/integrations/api/lims/sync", json={
            "patient_id": self.patient_id,
            "direction": "OUTBOUND",
            "document_id": lims_doc_id,
        })
        self.assertEqual(resp_lims_out.status_code, 200)
        self.assertEqual(resp_lims_out.get_json()["summary"]["report_number"], "LIMS-ACC-5501")

        # 4. Longitudinal EHR Import & Export
        resp_ehr_imp = self.client.post(f"/integrations/api/ehr/{self.patient_id}/import", json={
            "blood_group": "O+",
            "allergies": "Sulfa Drugs",
            "chronic_conditions": "Hypertension",
        })
        self.assertEqual(resp_ehr_imp.status_code, 200)
        self.assertEqual(resp_ehr_imp.get_json()["patient"]["blood_group"], "O+")

        resp_ehr_exp = self.client.get(f"/integrations/api/ehr/{self.patient_id}")
        self.assertEqual(resp_ehr_exp.status_code, 200)
        ehr = resp_ehr_exp.get_json()["ehr_record"]
        self.assertEqual(ehr["documents_count"], 2)
        self.assertGreaterEqual(len(ehr["observations"]), 1)
        self.assertEqual(ehr["clinical_profile"]["allergies"], "Sulfa Drugs")

        # Unauthorized patient blocked from reading other patient's EHR
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.pat2_user_id
            sess["role"] = "patient"
        self.assertEqual(self.client.get(f"/integrations/api/ehr/{self.patient_id}").status_code, 403)

        # 5. Medical Document Exchange (active consent succeeds; revoked consent denied)
        with self.app.app_context():
            directive = consent_service.create_consent_directive(
                patient_id=self.patient_id,
                requester_entity="Apollo Care Hospital",
                purpose="CARE_COORDINATION",
                document_ids=str(lims_doc_id),
                duration_days=5,
            )
            token = directive.access_token
            consent_id = directive.consent_id

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.hosp_id
            sess["role"] = "hospital_staff"

        resp_exch_ok = self.client.post("/integrations/api/exchange", json={
            "document_id": lims_doc_id,
            "target_facility": "Apollo Care Hospital",
            "consent_token": token,
            "protocol": "HL7_FHIR_R4",
        })
        self.assertEqual(resp_exch_ok.status_code, 200)
        exch_payload = resp_exch_ok.get_json()
        self.assertTrue(exch_payload["packet"]["target_registry_verified"])

        with self.app.app_context():
            consent_service.revoke_consent(consent_id, patient_id=self.patient_id)

        resp_exch_denied = self.client.post("/integrations/api/exchange", json={
            "document_id": lims_doc_id,
            "target_facility": "Apollo Care Hospital",
            "consent_token": token,
        })
        self.assertEqual(resp_exch_denied.status_code, 403)

        with self.app.app_context():
            self.assertGreaterEqual(ExternalSystemConnector.query.count(), 3)
            self.assertEqual(HealthcareExchangeRecord.query.filter_by(status="DENIED").count(), 1)
            self.assertGreaterEqual(HealthcareExchangeRecord.query.filter_by(status="COMPLETED").count(), 6)


if __name__ == "__main__":
    unittest.main()
