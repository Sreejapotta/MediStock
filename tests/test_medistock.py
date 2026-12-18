"""Comprehensive integration & unit tests for MediStock (SQLite local fallback & mocked AWS)."""

from datetime import date, timedelta
import os
from unittest.mock import patch
import pytest
from werkzeug.security import generate_password_hash

from app import create_app
from app.database.medicines_repo import create_medicine, get_medicine_by_id
from app.database.suppliers_repo import create_supplier
from app.database.users_repo import create_user, get_user_by_email
from app.expiry_monitoring.tracker import categorize_medicines_by_expiry, classify_expiry, is_dispensable
from app.notifications.alert_engine import evaluate_medicine_alerts
from app.stock_monitoring.monitor import evaluate_stock_and_notify, get_low_stock_medicines, is_low_stock
from config import Config


@pytest.fixture
def app(tmp_path):
    db_file = str(tmp_path / "test_medistock.db")

    class TestConfig(Config):
        TESTING = True
        FLASK_ENV = "development"
        SECRET_KEY = "test-secret-key"
        DB_BACKEND = "sqlite"
        SQLITE_DB_PATH = db_file
        ENABLE_DEV_SEED = False
        CSRF_ENABLED = False
        ENABLE_CLOUDWATCH_LOGGING = False
        SNS_TOPIC_ARN = ""

    application = create_app(TestConfig)
    with application.app_context():
        create_user(
            name="Admin User",
            email="admin@test.local",
            password_hash=generate_password_hash("AdminPass123"),
            role="Admin",
        )
        create_user(
            name="Manager User",
            email="manager@test.local",
            password_hash=generate_password_hash("ManagerPass123"),
            role="Inventory Manager",
        )
        create_user(
            name="Staff User",
            email="staff@test.local",
            password_hash=generate_password_hash("StaffPass123"),
            role="Staff",
        )
    return application


@pytest.fixture
def client(app):
    return app.test_client()


def _login(client, email, password):
    return client.post(
        "/login",
        data={"email": email, "password": password},
        follow_redirects=False,
    )


def test_public_pages_and_auth_protection(client):
    home = client.get("/")
    assert home.status_code == 200
    assert b"MediStock" in home.data

    health = client.get("/health")
    assert health.status_code == 200
    data = health.get_json()
    assert data["status"] == "healthy"
    assert data["database_backend"] == "sqlite"

    for route in [
        "/dashboard",
        "/medicines",
        "/medicines/add",
        "/stock-management",
        "/expiry-tracking",
        "/notifications",
        "/suppliers",
        "/reports",
        "/users",
        "/profile",
    ]:
        resp = client.get(route)
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]

    assert client.get("/api/medicines").status_code == 401


def test_registration_login_logout_and_password_hashing(client, app):
    reg = client.post(
        "/register",
        data={
            "name": "Dr. Neha Rao",
            "email": "neha@hospital.org",
            "phone": "+91-9811111111",
            "department": "ICU",
            "password": "StrongPassword9",
            "confirm_password": "StrongPassword9",
        },
        follow_redirects=False,
    )
    assert reg.status_code == 302
    assert "/login" in reg.headers["Location"]

    with app.app_context():
        user = get_user_by_email("neha@hospital.org")
        assert user is not None
        assert user["role"] == "Staff"
        assert user["password_hash"] != "StrongPassword9"
        assert user["password_hash"].startswith(("scrypt:", "pbkdf2:"))

    # Bad login fails
    bad = _login(client, "neha@hospital.org", "WrongPass1")
    assert bad.status_code == 200
    assert b"Invalid email address or password" in bad.data

    # Good login succeeds
    good = _login(client, "neha@hospital.org", "StrongPassword9")
    assert good.status_code == 302
    assert "/dashboard" in good.headers["Location"]

    # Logout clears session
    out = client.post("/logout", follow_redirects=False)
    assert out.status_code == 302
    assert client.get("/dashboard").status_code == 302


def test_csrf_protection_enforced_when_enabled(tmp_path):
    class CsrfConfig(Config):
        TESTING = True
        DB_BACKEND = "sqlite"
        SQLITE_DB_PATH = str(tmp_path / "csrf.db")
        ENABLE_DEV_SEED = False
        CSRF_ENABLED = True

    csrf_app = create_app(CsrfConfig)
    c = csrf_app.test_client()
    resp = c.post("/login", data={"email": "a@b.com", "password": "Password1"})
    assert resp.status_code == 400


def test_role_based_access_control(client):
    # Staff cannot access /users or /medicines/add or /suppliers/add
    _login(client, "staff@test.local", "StaffPass123")
    assert client.get("/users").status_code == 302
    assert client.get("/medicines/add").status_code == 302
    assert client.post("/suppliers/add", data={"supplier_name": "X"}).status_code == 302
    client.post("/logout")

    # Inventory Manager can access /medicines/add but NOT /users
    _login(client, "manager@test.local", "ManagerPass123")
    assert client.get("/medicines/add").status_code == 200
    assert client.get("/users").status_code == 302
    client.post("/logout")

    # Admin can access /users and change roles
    _login(client, "admin@test.local", "AdminPass123")
    assert client.get("/users").status_code == 200


def test_supplier_and_medicine_crud_duplicate_batch_and_pagination(client, app):
    _login(client, "manager@test.local", "ManagerPass123")

    # Add supplier
    sup_resp = client.post(
        "/suppliers/add",
        data={
            "supplier_name": "MedLine Pharma",
            "contact_person": "Vikram",
            "phone": "+91-9800000001",
            "email": "orders@medline.test",
            "address": "Mumbai",
            "supplied_medicines": "Paracetamol",
        },
        follow_redirects=True,
    )
    assert sup_resp.status_code == 200
    assert b"MedLine Pharma" in sup_resp.data

    with app.app_context():
        sups = client.get("/api/suppliers").get_json()["suppliers"]
        sup_id = sups[0]["supplier_id"]

    # Add medicine batch
    mfg = (date.today() - timedelta(days=30)).isoformat()
    exp = (date.today() + timedelta(days=180)).isoformat()
    add_resp = client.post(
        "/medicines/add",
        data={
            "medicine_name": "Paracetamol 500mg",
            "generic_name": "Acetaminophen",
            "category": "Analgesics",
            "manufacturer": "Cipla",
            "batch_number": "BATCH-TEST-01",
            "quantity": "100",
            "unit": "Tablets",
            "purchase_price": "2.50",
            "supplier_id": sup_id,
            "supplier": "MedLine Pharma",
            "manufacturing_date": mfg,
            "expiry_date": exp,
            "min_stock_threshold": "25",
            "storage_location": "Rack A1",
        },
        follow_redirects=True,
    )
    assert add_resp.status_code == 200
    assert b"Paracetamol 500mg" in add_resp.data
    assert b"BATCH-TEST-01" in add_resp.data

    # Duplicate batch must be rejected
    dup_resp = client.post(
        "/medicines/add",
        data={
            "medicine_name": "Paracetamol 500mg",
            "generic_name": "Acetaminophen",
            "category": "Analgesics",
            "manufacturer": "Cipla",
            "batch_number": "batch-test-01",
            "quantity": "50",
            "unit": "Tablets",
            "purchase_price": "2.50",
            "supplier_id": sup_id,
            "supplier": "MedLine Pharma",
            "manufacturing_date": mfg,
            "expiry_date": exp,
            "min_stock_threshold": "25",
            "storage_location": "Rack A1",
        },
        follow_redirects=True,
    )
    assert b"Duplicate batch record" in dup_resp.data

    # Cannot delete supplier linked to batch
    del_sup = client.post(f"/suppliers/{sup_id}/delete", follow_redirects=True)
    assert b"Cannot delete" in del_sup.data


def test_stock_movements_negative_prevention_and_expired_block(client, app):
    _login(client, "staff@test.local", "StaffPass123")

    with app.app_context():
        sup = create_supplier(
            {
                "supplier_name": "Apex Bio",
                "contact_person": "Sunita",
                "phone": "9811112222",
                "email": "apex@test.local",
                "address": "Hyderabad",
            }
        )
        valid_med = create_medicine(
            {
                "medicine_name": "Amoxicillin 500mg",
                "generic_name": "Amoxicillin",
                "category": "Antibiotics",
                "manufacturer": "Sun Pharma",
                "batch_number": "BATCH-AMX-1",
                "quantity": 30,
                "unit": "Capsules",
                "purchase_price": 5.0,
                "supplier_id": sup["supplier_id"],
                "supplier": sup["supplier_name"],
                "manufacturing_date": (date.today() - timedelta(days=60)).isoformat(),
                "expiry_date": (date.today() + timedelta(days=200)).isoformat(),
                "min_stock_threshold": 20,
                "storage_location": "Rack B1",
            }
        )
        expired_med = create_medicine(
            {
                "medicine_name": "Expired Cough Syrup",
                "generic_name": "Dextromethorphan",
                "category": "Respiratory",
                "manufacturer": "GSK",
                "batch_number": "BATCH-EXP-1",
                "quantity": 15,
                "unit": "Bottles",
                "purchase_price": 55.0,
                "supplier_id": sup["supplier_id"],
                "supplier": sup["supplier_name"],
                "manufacturing_date": (date.today() - timedelta(days=400)).isoformat(),
                "expiry_date": (date.today() - timedelta(days=5)).isoformat(),
                "min_stock_threshold": 5,
                "storage_location": "Quarantine",
            }
        )
        valid_id = valid_med["medicine_id"]
        expired_id = expired_med["medicine_id"]

    # Negative stock prevention: trying to issue 50 from 30
    over_out = client.post(
        "/stock-management",
        data={"medicine_id": valid_id, "movement_type": "OUT", "quantity": "50"},
        follow_redirects=True,
    )
    assert b"Insufficient stock" in over_out.data
    with app.app_context():
        assert get_medicine_by_id(valid_id)["quantity"] == 30

    # Valid OUT movement crosses <= threshold (30 - 10 = 20 <= 20) -> triggers LOW_STOCK alert!
    ok_out = client.post(
        "/stock-management",
        data={"medicine_id": valid_id, "movement_type": "OUT", "quantity": "10", "reference_no": "RX-101"},
        follow_redirects=True,
    )
    assert ok_out.status_code == 200
    with app.app_context():
        assert get_medicine_by_id(valid_id)["quantity"] == 20

    # Expired batch dispensing must be blocked
    exp_out = client.post(
        "/stock-management",
        data={"medicine_id": expired_id, "movement_type": "OUT", "quantity": "2"},
        follow_redirects=True,
    )
    assert b"EXPIRED" in exp_out.data
    with app.app_context():
        assert get_medicine_by_id(expired_id)["quantity"] == 15

    # Dashboard must NOT treat expired stock (15 bottles) as available stock
    dash = client.get("/api/dashboard-summary").get_json()
    assert dash["total_quantity"] == 20
    assert dash["expired_quantity"] == 15
    assert dash["expired_count"] == 1


def test_expiry_classification_and_deduplicated_alerts(app):
    ref = date(2026, 12, 15)
    m_exp = {"medicine_id": "1", "medicine_name": "OldMed", "expiry_date": (ref - timedelta(days=1)).isoformat()}
    m_30 = {"medicine_id": "2", "medicine_name": "Soon30", "expiry_date": (ref + timedelta(days=15)).isoformat()}
    m_60 = {"medicine_id": "3", "medicine_name": "Soon60", "expiry_date": (ref + timedelta(days=45)).isoformat()}
    m_ok = {"medicine_id": "4", "medicine_name": "Fresh", "expiry_date": (ref + timedelta(days=120)).isoformat()}

    assert classify_expiry(m_exp["expiry_date"], ref)["code"] == "EXPIRED"
    assert is_dispensable(m_exp, ref) is False
    assert is_dispensable(m_30, ref) is True
    buckets = categorize_medicines_by_expiry([m_exp, m_30, m_60, m_ok], ref)
    assert len(buckets["expired"]) == 1
    assert len(buckets["expiring_30"]) == 1
    assert len(buckets["expiring_60"]) == 1
    assert len(buckets["valid"]) == 1

    # Low stock includes <= threshold
    assert is_low_stock({"quantity": 20, "min_stock_threshold": 20}) is True
    assert is_low_stock({"quantity": 21, "min_stock_threshold": 20}) is False

    # Deduplication + local fallback mode + mocked SNS mode
    with app.app_context():
        sup = create_supplier(
            {
                "supplier_name": "LocalSup",
                "contact_person": "A",
                "phone": "123",
                "email": "a@b.c",
                "address": "Addr",
            }
        )
        med = create_medicine(
            {
                "medicine_name": "Insulin",
                "generic_name": "Insulin",
                "category": "Diabetes Care",
                "manufacturer": "Biocon",
                "batch_number": "BATCH-INS-99",
                "quantity": 5,
                "unit": "Vials",
                "purchase_price": 400.0,
                "supplier_id": sup["supplier_id"],
                "supplier": "LocalSup",
                "manufacturing_date": (date.today() - timedelta(days=100)).isoformat(),
                "expiry_date": (date.today() + timedelta(days=10)).isoformat(),
                "min_stock_threshold": 10,
                "storage_location": "Cold Room",
            }
        )
        first_alerts = evaluate_medicine_alerts(med)
        assert len(first_alerts) == 2  # LOW_STOCK + EXPIRING_30
        assert all(a["channel"] == "LOCAL" and a["delivery_status"] == "LOCAL_LOGGED" for a in first_alerts)

        # Second evaluation same day must deduplicate (0 new alerts)
        second_alerts = evaluate_medicine_alerts(med)
        assert second_alerts == []


def test_reports_all_scopes_and_csv_export(client, app):
    _login(client, "admin@test.local", "AdminPass123")
    with app.app_context():
        sup = create_supplier(
            {
                "supplier_name": "CarePlus",
                "contact_person": "Raj",
                "phone": "999",
                "email": "care@test.local",
                "address": "Bengaluru",
            }
        )
        create_medicine(
            {
                "medicine_name": "Vitamin D3",
                "generic_name": "Cholecalciferol",
                "category": "Vitamins & Supplements",
                "manufacturer": "Abbott",
                "batch_number": "BATCH-VIT-1",
                "quantity": 10,
                "unit": "Strips",
                "purchase_price": 80.0,
                "supplier_id": sup["supplier_id"],
                "supplier": "CarePlus",
                "manufacturing_date": (date.today() - timedelta(days=50)).isoformat(),
                "expiry_date": (date.today() + timedelta(days=25)).isoformat(),
                "min_stock_threshold": 15,
                "storage_location": "Shelf C",
            }
        )

    for scope in ["stock", "low_stock", "expiry", "expired", "movements", "suppliers"]:
        page = client.get(f"/reports?scope={scope}")
        assert page.status_code == 200

        csv_resp = client.get(f"/reports/export?scope={scope}&format=csv")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.content_type

        pdf_resp = client.get(f"/reports/export?scope={scope}&format=pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.data.startswith(b"%PDF")


def test_profile_update_and_password_change(client):
    _login(client, "staff@test.local", "StaffPass123")
    upd = client.post(
        "/profile",
        data={
            "form_action": "profile",
            "name": "Staff Updated",
            "phone": "+91-9000000000",
            "department": "ER Pharmacy",
            "notify_email": "on",
        },
        follow_redirects=True,
    )
    assert b"Staff Updated" in upd.data

    pw_resp = client.post(
        "/profile",
        data={
            "form_action": "password",
            "current_password": "StaffPass123",
            "new_password": "NewStaffPass456",
            "confirm_password": "NewStaffPass456",
        },
        follow_redirects=True,
    )
    assert b"Password updated successfully" in pw_resp.data


def test_cognito_mode_login_and_jwt_verification(tmp_path):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from cryptography.hazmat.primitives.asymmetric import rsa
    import jwt

    class CognitoTestConfig(Config):
        TESTING = True
        FLASK_ENV = "production"
        SECRET_KEY = "cognito-test-secret"
        AUTH_BACKEND = "cognito"
        COGNITO_USER_POOL_ID = "ap-south-1_TestPool"
        COGNITO_APP_CLIENT_ID = "testclientid123"
        DB_BACKEND = "sqlite"
        SQLITE_DB_PATH = str(tmp_path / "cog.db")
        ENABLE_DEV_SEED = False
        CSRF_ENABLED = False
        ENABLE_CLOUDWATCH_LOGGING = False

    cog_app = create_app(CognitoTestConfig)
    c = cog_app.test_client()

    health = c.get("/health").get_json()
    assert health["auth_backend"] == "cognito"

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    now = datetime.now(timezone.utc)
    issuer = f"https://cognito-idp.{CognitoTestConfig.AWS_REGION}.amazonaws.com/{CognitoTestConfig.COGNITO_USER_POOL_ID}"
    id_token = jwt.encode(
        {
            "sub": "cog-sub-1",
            "email": "cogadmin@hospital.org",
            "name": "Cognito Admin",
            "cognito:groups": ["Admin"],
            "aud": CognitoTestConfig.COGNITO_APP_CLIENT_ID,
            "iss": issuer,
            "token_use": "id",
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )
    access_token = jwt.encode(
        {
            "sub": "cog-sub-1",
            "client_id": CognitoTestConfig.COGNITO_APP_CLIENT_ID,
            "iss": issuer,
            "token_use": "access",
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )
    fake_jwk = SimpleNamespace(get_signing_key_from_jwt=lambda _t: SimpleNamespace(key=public_key))

    with patch("app.auth.token_verifier._get_jwk_client", return_value=fake_jwk), \
         patch(
             "app.routes.auth_routes.authenticate_user",
             return_value={"IdToken": id_token, "AccessToken": access_token, "RefreshToken": "ref-1"},
         ):
        resp = c.post(
            "/login",
            data={"email": "cogadmin@hospital.org", "password": "Password123"},
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert "/dashboard" in resp.headers["Location"]

        # Authenticated session can access Admin user management
        users_page = c.get("/users")
        assert users_page.status_code == 200
        assert b"cogadmin@hospital.org" in users_page.data


def test_s3_document_download_and_report_archive(tmp_path):
    import io

    class S3TestConfig(Config):
        TESTING = True
        FLASK_ENV = "development"
        SECRET_KEY = "s3-test-secret"
        DB_BACKEND = "sqlite"
        SQLITE_DB_PATH = str(tmp_path / "s3.db")
        ENABLE_DEV_SEED = False
        CSRF_ENABLED = False
        ENABLE_CLOUDWATCH_LOGGING = False
        S3_BUCKET_NAME = "medistock-test-bucket"

    s3_app = create_app(S3TestConfig)
    with s3_app.app_context():
        create_user(
            name="Admin",
            email="s3admin@test.local",
            password_hash=generate_password_hash("AdminPass123"),
            role="Admin",
        )
    c = s3_app.test_client()
    _login(c, "s3admin@test.local", "AdminPass123")

    with patch("app.routes.medicine_routes.upload_file_to_s3", return_value={"s3_key": "uploads/medicines/doc.pdf", "filename": "doc.pdf"}) as mock_up, \
         patch("app.routes.medicine_routes.generate_presigned_download_url", return_value="https://s3.example.com/presigned-doc"), \
         patch("app.routes.report_routes.upload_bytes_to_s3") as mock_rep_up, \
         patch("app.routes.report_routes.list_reports_in_s3", return_value=[]):
        add = c.post(
            "/medicines/add",
            data={
                "medicine_name": "Cefixime",
                "generic_name": "Cefixime",
                "category": "Antibiotics",
                "manufacturer": "Cipla",
                "batch_number": "BATCH-S3-1",
                "quantity": "40",
                "unit": "Tablets",
                "purchase_price": "12.5",
                "supplier": "MedLine",
                "manufacturing_date": (date.today() - timedelta(days=10)).isoformat(),
                "expiry_date": (date.today() + timedelta(days=180)).isoformat(),
                "min_stock_threshold": "10",
                "storage_location": "Shelf A1",
                "medicine_document": (io.BytesIO(b"%PDF-1.4 mock"), "certificate.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert add.status_code == 302
        mock_up.assert_called_once()
        med_id = add.headers["Location"].rstrip("/").split("/")[-1]

        dl = c.get(f"/medicines/{med_id}/document", follow_redirects=False)
        assert dl.status_code == 302
        assert dl.headers["Location"] == "https://s3.example.com/presigned-doc"

        exp = c.get("/reports/export?scope=stock&format=csv")
        assert exp.status_code == 200
        mock_rep_up.assert_called_once()


def test_s3_medicine_image_upload_and_presigned_view(tmp_path):
    import io

    class ImgS3Config(Config):
        TESTING = True
        FLASK_ENV = "development"
        SECRET_KEY = "s3-img-secret"
        DB_BACKEND = "sqlite"
        SQLITE_DB_PATH = str(tmp_path / "s3img.db")
        ENABLE_DEV_SEED = False
        CSRF_ENABLED = False
        ENABLE_CLOUDWATCH_LOGGING = False
        S3_BUCKET_NAME = "medistock-test-bucket"

    app_s3 = create_app(ImgS3Config)
    with app_s3.app_context():
        create_user(
            name="Admin",
            email="imgadmin@test.local",
            password_hash=generate_password_hash("AdminPass123"),
            role="Admin",
        )
    c = app_s3.test_client()
    _login(c, "imgadmin@test.local", "AdminPass123")

    with patch(
        "app.routes.medicine_routes.upload_file_to_s3",
        return_value={"s3_key": "uploads/images/box.png", "filename": "box.png"},
    ) as mock_up, patch(
        "app.routes.medicine_routes.generate_presigned_download_url",
        return_value="https://s3.example.com/presigned-img",
    ):
        add = c.post(
            "/medicines/add",
            data={
                "medicine_name": "Amoxicillin",
                "generic_name": "Amoxicillin",
                "category": "Antibiotics",
                "manufacturer": "Sun",
                "batch_number": "BATCH-IMG-1",
                "quantity": "25",
                "unit": "Capsules",
                "purchase_price": "5.0",
                "supplier": "MedLine",
                "manufacturing_date": (date.today() - timedelta(days=10)).isoformat(),
                "expiry_date": (date.today() + timedelta(days=180)).isoformat(),
                "min_stock_threshold": "10",
                "storage_location": "Shelf B1",
                "medicine_image": (io.BytesIO(b"\x89PNG\r\n\x1a\n"), "box.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        assert add.status_code == 302
        mock_up.assert_called_once()
        med_id = add.headers["Location"].rstrip("/").split("/")[-1]

        img_resp = c.get(f"/medicines/{med_id}/image", follow_redirects=False)
        assert img_resp.status_code == 302
        assert img_resp.headers["Location"] == "https://s3.example.com/presigned-img"


def test_real_aws_status_never_fakes_connected_without_credentials(client):
    from botocore.exceptions import NoCredentialsError

    _login(client, "admin@test.local", "AdminPass123")
    with patch("aws_connection_test.get_boto3_session", side_effect=NoCredentialsError()):
        resp = client.get("/api/aws-status")
        assert resp.status_code == 503
        data = resp.get_json()
        assert data["overall_connected"] is False
        assert data["services"]["sts"]["status"] == "NOT CONNECTED"


def test_dynamodb_setup_definitions():
    from dynamodb_setup import build_table_definitions

    defs = build_table_definitions()
    names = {d["TableName"] for d in defs}
    assert {
        "MediStock_Users",
        "MediStock_Medicines",
        "MediStock_Suppliers",
        "MediStock_InventoryTransactions",
        "MediStock_Notifications",
    } == names


def test_lambda_monitor_schema_and_deduplication():
    import json
    from types import SimpleNamespace
    from lambda_functions import stock_expiry_monitor as lam

    sample_meds = [
        {
            "medicine_id": "m-low",
            "medicine_name": "Paracetamol",
            "batch_number": "B1",
            "quantity": 5,
            "min_stock_threshold": 20,
            "expiry_date": (date.today() + timedelta(days=10)).isoformat(),
        },
        {
            "medicine_id": "m-exp",
            "medicine_name": "OldSyrup",
            "batch_number": "B2",
            "quantity": 0,
            "min_stock_threshold": 10,
            "expiry_date": (date.today() - timedelta(days=5)).isoformat(),
        },
    ]
    recorded = []

    class FakeTable:
        def __init__(self, name):
            self.name = name

        def scan(self):
            return {"Items": sample_meds if "Medicines" in self.name else recorded}

        def put_item(self, Item):
            recorded.append(Item)

    sns_calls = []
    fake_ddb = SimpleNamespace(Table=lambda name: FakeTable(name))
    fake_sns = SimpleNamespace(publish=lambda **kw: sns_calls.append(kw) or {"MessageId": "1"})

    with patch.object(lam, "SNS_TOPIC_ARN", "arn:aws:sns:ap-south-1:123456789012:MediStock-Alerts"), \
         patch.object(lam, "_get_dynamodb", return_value=fake_ddb), \
         patch.object(lam, "_get_sns", return_value=fake_sns):
        res = lam.lambda_handler({}, None)
        body = json.loads(res["body"])
        assert res["statusCode"] == 200
        assert body["low_stock_alerts"] == 2
        assert body["expiry_alerts"] == 2
        assert len(sns_calls) == 4
        assert all(r["status"] == "UNREAD" and r["channel"] == "SNS" and "severity" in r for r in recorded)

        # Second invocation same day must deduplicate
        res2 = lam.lambda_handler({}, None)
        body2 = json.loads(res2["body"])
        assert body2["low_stock_alerts"] == 0
        assert body2["expiry_alerts"] == 0

