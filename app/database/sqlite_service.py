"""SQLite local development fallback database and dev-only demo data seeder."""

from contextlib import contextmanager
from datetime import date, timedelta
import os
import sqlite3
import uuid
from flask import current_app
from werkzeug.security import generate_password_hash

from app.database.dynamodb_service import is_dynamodb_active, utc_now_iso


@contextmanager
def get_sqlite_conn():
    """Yield a SQLite connection with Row factory and auto-commit/rollback."""
    db_path = current_app.config["SQLITE_DB_PATH"]
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_sqlite_schema() -> None:
    """Create local SQLite tables matching the DynamoDB schema."""
    with get_sqlite_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'Staff',
                phone TEXT DEFAULT '',
                department TEXT DEFAULT 'Central Pharmacy',
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                notify_email INTEGER NOT NULL DEFAULT 1,
                notify_low_stock INTEGER NOT NULL DEFAULT 1,
                notify_expiry INTEGER NOT NULL DEFAULT 1,
                registration_date TEXT NOT NULL,
                updated_date TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS suppliers (
                supplier_id TEXT PRIMARY KEY,
                supplier_name TEXT NOT NULL,
                contact_person TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT NOT NULL,
                address TEXT NOT NULL,
                supplied_medicines TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_date TEXT NOT NULL,
                updated_date TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS medicines (
                medicine_id TEXT PRIMARY KEY,
                medicine_name TEXT NOT NULL,
                generic_name TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL,
                manufacturer TEXT NOT NULL,
                batch_number TEXT NOT NULL UNIQUE,
                quantity INTEGER NOT NULL DEFAULT 0,
                unit TEXT NOT NULL DEFAULT 'Tablets',
                purchase_price REAL NOT NULL DEFAULT 0.0,
                supplier_id TEXT DEFAULT '',
                supplier TEXT NOT NULL,
                supplier_contact TEXT DEFAULT '',
                manufacturing_date TEXT NOT NULL,
                expiry_date TEXT NOT NULL,
                min_stock_threshold INTEGER NOT NULL DEFAULT 10,
                storage_location TEXT NOT NULL DEFAULT 'Main Store',
                facility TEXT NOT NULL DEFAULT 'Central Pharmacy',
                document_s3_key TEXT DEFAULT '',
                document_filename TEXT DEFAULT '',
                image_s3_key TEXT DEFAULT '',
                image_filename TEXT DEFAULT '',
                created_by TEXT DEFAULT '',
                created_date TEXT NOT NULL,
                updated_date TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stock_movements (
                movement_id TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL DEFAULT 'MOVEMENT',
                medicine_id TEXT NOT NULL,
                medicine_name TEXT NOT NULL,
                batch_number TEXT DEFAULT '',
                movement_type TEXT NOT NULL,
                quantity_change INTEGER NOT NULL DEFAULT 0,
                previous_quantity INTEGER NOT NULL DEFAULT 0,
                updated_quantity INTEGER NOT NULL DEFAULT 0,
                user_id TEXT NOT NULL,
                user_name TEXT DEFAULT '',
                reference_no TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                movement_date TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                notification_id TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL DEFAULT 'NOTIFICATION',
                medicine_id TEXT NOT NULL,
                medicine_name TEXT NOT NULL,
                batch_number TEXT DEFAULT '',
                notification_type TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'WARNING',
                dedup_key TEXT NOT NULL,
                message TEXT NOT NULL,
                channel TEXT NOT NULL DEFAULT 'LOCAL',
                delivery_status TEXT NOT NULL DEFAULT 'LOCAL_LOGGED',
                status TEXT NOT NULL DEFAULT 'UNREAD',
                notification_date TEXT NOT NULL,
                acknowledged_by TEXT DEFAULT '',
                acknowledged_at TEXT DEFAULT ''
            );
            """
        )
        # Idempotent column migration for existing SQLite databases
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(medicines)").fetchall()}
        for col_name in ("image_s3_key", "image_filename"):
            if col_name not in cols:
                conn.execute(f"ALTER TABLE medicines ADD COLUMN {col_name} TEXT DEFAULT ''")


def seed_development_data() -> None:
    """Seed demo accounts and sample medical inventory ONLY in local development mode."""
    if current_app.config.get("FLASK_ENV") == "production":
        return
    if not current_app.config.get("ENABLE_DEV_SEED", True):
        return
    if current_app.config.get("TESTING"):
        return

    now = utc_now_iso()
    today = date.today()

    with get_sqlite_conn() as conn:
        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count == 0:
            demo_users = [
                (
                    str(uuid.uuid4()),
                    "Dr. Aarav Mehta (Demo Admin)",
                    "admin@medistock.local",
                    generate_password_hash("Admin@1234"),
                    "Admin",
                    "+91-9876543210",
                    "Hospital Pharmacy Administration",
                    "ACTIVE",
                    now,
                    now,
                ),
                (
                    str(uuid.uuid4()),
                    "Priya Nair (Demo Manager)",
                    "manager@medistock.local",
                    generate_password_hash("Manager@1234"),
                    "Inventory Manager",
                    "+91-9876543211",
                    "Central Medical Store",
                    "ACTIVE",
                    now,
                    now,
                ),
                (
                    str(uuid.uuid4()),
                    "Rohan Verma (Demo Staff)",
                    "staff@medistock.local",
                    generate_password_hash("Staff@1234"),
                    "Staff",
                    "+91-9876543212",
                    "Dispensing Counter A",
                    "ACTIVE",
                    now,
                    now,
                ),
            ]
            conn.executemany(
                """
                INSERT INTO users (
                    user_id, name, email, password_hash, role, phone, department,
                    status, registration_date, updated_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                demo_users,
            )

        sup_count = conn.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0]
        sup_ids = []
        if sup_count == 0:
            suppliers = [
                (
                    str(uuid.uuid4()),
                    "MedLine Pharma Distributors",
                    "Vikram Malhotra",
                    "+91-9820112233",
                    "orders@medlinepharma.example",
                    "Plot 42, Pharma Industrial Park, Mumbai 400093",
                    "Paracetamol 500mg, Amoxicillin 500mg, Azithromycin 250mg",
                    "Primary general & antibiotic supplier",
                    "ACTIVE",
                    now,
                    now,
                ),
                (
                    str(uuid.uuid4()),
                    "Apex BioCare Solutions",
                    "Sunita Kulkarni",
                    "+91-9811445566",
                    "supply@apexbiocare.example",
                    "18 Healthcare Enclave, Hyderabad 500081",
                    "Insulin Glargine, Epinephrine Injection, Cefixime",
                    "Cold-chain biologics & emergency ICU stock",
                    "ACTIVE",
                    now,
                    now,
                ),
                (
                    str(uuid.uuid4()),
                    "CarePlus Surgical & Meds",
                    "Rajesh Kapoor",
                    "+91-9900778899",
                    "dispatch@careplusmeds.example",
                    "77 Medical Square, Bengaluru 560001",
                    "Salbutamol Inhaler, ORS Powder, Vitamin D3",
                    "Respiratory & outpatient formulations",
                    "ACTIVE",
                    now,
                    now,
                ),
            ]
            conn.executemany(
                """
                INSERT INTO suppliers (
                    supplier_id, supplier_name, contact_person, phone, email, address,
                    supplied_medicines, notes, status, created_date, updated_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                suppliers,
            )
            sup_ids = [(s[0], s[1], s[3]) for s in suppliers]
        else:
            rows = conn.execute("SELECT supplier_id, supplier_name, phone FROM suppliers").fetchall()
            sup_ids = [(r["supplier_id"], r["supplier_name"], r["phone"]) for r in rows]

        med_count = conn.execute("SELECT COUNT(*) FROM medicines").fetchone()[0]
        if med_count == 0 and sup_ids:
            s1, s2, s3 = sup_ids[0], sup_ids[min(1, len(sup_ids) - 1)], sup_ids[min(2, len(sup_ids) - 1)]
            sample_meds = [
                # Healthy stock
                (
                    str(uuid.uuid4()), "Paracetamol 500mg", "Acetaminophen", "Analgesics",
                    "Cipla Healthcare", "BATCH-PCM-2601", 420, "Tablets", 1.85,
                    s1[0], s1[1], s1[2],
                    (today - timedelta(days=90)).isoformat(),
                    (today + timedelta(days=365)).isoformat(),
                    100, "Rack A1 - Shelf 2", "Central Pharmacy", now, now,
                ),
                # Low stock + healthy expiry
                (
                    str(uuid.uuid4()), "Amoxicillin 500mg", "Amoxicillin Trihydrate", "Antibiotics",
                    "Sun Pharma", "BATCH-AMX-2602", 25, "Capsules", 4.50,
                    s1[0], s1[1], s1[2],
                    (today - timedelta(days=120)).isoformat(),
                    (today + timedelta(days=240)).isoformat(),
                    50, "Rack B2 - Shelf 1", "Central Pharmacy", now, now,
                ),
                # Expiring within 30 days + low stock
                (
                    str(uuid.uuid4()), "Insulin Glargine 100IU", "Insulin Glargine", "Diabetes Care",
                    "Biocon Biologics", "BATCH-INS-2603", 12, "Vials", 480.00,
                    s2[0], s2[1], s2[2],
                    (today - timedelta(days=280)).isoformat(),
                    (today + timedelta(days=18)).isoformat(),
                    15, "Cold Storage 2-8C (Unit 1)", "ICU Wing", now, now,
                ),
                # Expiring within 60 days
                (
                    str(uuid.uuid4()), "Salbutamol Inhaler 100mcg", "Salbutamol Sulfate", "Respiratory",
                    "GSK Pharma", "BATCH-SLB-2604", 65, "Units", 145.00,
                    s3[0], s3[1], s3[2],
                    (today - timedelta(days=200)).isoformat(),
                    (today + timedelta(days=45)).isoformat(),
                    20, "Rack C1 - Shelf 4", "Outpatient Clinic", now, now,
                ),
                # Expired batch (must be blocked from dispensing)
                (
                    str(uuid.uuid4()), "Azithromycin 250mg", "Azithromycin Dihydrate", "Antibiotics",
                    "Dr. Reddy's Labs", "BATCH-AZM-2509", 30, "Tablets", 12.20,
                    s1[0], s1[1], s1[2],
                    (today - timedelta(days=420)).isoformat(),
                    (today - timedelta(days=12)).isoformat(),
                    25, "Quarantine Zone Q1", "Central Pharmacy", now, now,
                ),
                # Out of stock
                (
                    str(uuid.uuid4()), "Epinephrine 1mg/mL", "Adrenaline", "Emergency & ICU",
                    "Zydus Lifesciences", "BATCH-EPI-2605", 0, "Ampoules", 38.00,
                    s2[0], s2[1], s2[2],
                    (today - timedelta(days=60)).isoformat(),
                    (today + timedelta(days=300)).isoformat(),
                    15, "Emergency Crash Cart Vault", "Emergency Department", now, now,
                ),
                # Valid healthy
                (
                    str(uuid.uuid4()), "Atorvastatin 20mg", "Atorvastatin Calcium", "Cardiovascular",
                    "Lupin Pharma", "BATCH-ATR-2606", 210, "Tablets", 6.75,
                    s3[0], s3[1], s3[2],
                    (today - timedelta(days=45)).isoformat(),
                    (today + timedelta(days=450)).isoformat(),
                    60, "Rack D3 - Shelf 1", "Central Pharmacy", now, now,
                ),
            ]
            conn.executemany(
                """
                INSERT INTO medicines (
                    medicine_id, medicine_name, generic_name, category, manufacturer,
                    batch_number, quantity, unit, purchase_price, supplier_id, supplier,
                    supplier_contact, manufacturing_date, expiry_date, min_stock_threshold,
                    storage_location, facility, created_date, updated_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                sample_meds,
            )

            # Seed initial stock movement history for sample medicines
            movements = []
            for m in sample_meds:
                movements.append(
                    (
                        str(uuid.uuid4()),
                        "MOVEMENT",
                        m[0],
                        m[1],
                        m[5],
                        "IN",
                        m[6],
                        0,
                        m[6],
                        "dev-seed",
                        "System Seed (Dev)",
                        f"INIT-{m[5]}",
                        "Sample initial batch stock (dev mode)",
                        now,
                    )
                )
            conn.executemany(
                """
                INSERT INTO stock_movements (
                    movement_id, entity_type, medicine_id, medicine_name, batch_number,
                    movement_type, quantity_change, previous_quantity, updated_quantity,
                    user_id, user_name, reference_no, notes, movement_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                movements,
            )


def init_database(app) -> None:
    """Initialize local SQLite fallback when DynamoDB is not active."""
    with app.app_context():
        if not is_dynamodb_active():
            init_sqlite_schema()
            seed_development_data()
