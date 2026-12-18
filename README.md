# MediStock — Cloud-Based Medical Inventory Management & Automated Stock Monitoring System

MediStock is a full-stack responsive web application built with **Python Flask**, **Bootstrap 5**, **Chart.js**, **AWS DynamoDB** (with automatic **SQLite local development fallback**), **AWS SNS** (with local notification fallback), **AWS IAM**, and **AWS EC2**.

---

## Key Features

- **User Authentication & RBAC**: Registration, login, logout, Werkzeug PBKDF2 password hashing, CSRF protection, secure session cookies, and 3 roles (`Admin`, `Inventory Manager`, `Staff`).
- **Live Healthcare Dashboard**: Real-time KPIs from the database (total batches, non-expired available units, inventory value, low-stock count, expired/near-expiry counts) + interactive Chart.js charts.
- **Medicine & Batch Management**: Full CRUD for medicine batches (`medicine_id`, `medicine_name`, `generic_name`, `category`, `manufacturer`, `batch_number`, `quantity`, `unit`, `purchase_price`, `supplier`, `manufacturing_date`, `expiry_date`, `min_stock_threshold`, `storage_location`), duplicate batch prevention, search, category/batch/status filters, pagination, and dedicated **Medicine Batch Details** view.
- **Stock Management & Movement Ledger**: Incoming (`IN`) and Outgoing (`OUT`) stock movements with negative-stock prevention, strict expired-batch blocking, and full audit history.
- **Expiry Tracking**: Tracks Expired, Expiring <= 30 days, Expiring 31–60 days, and Valid batches with date-range filtering; expired stock is never counted as available stock.
- **Automated Alerts & Notification Centre**: Evaluates stock (`quantity <= min_stock_threshold`) and expiry (`EXPIRED`, `EXPIRING_30`) automatically after every update, deduplicates daily alerts, sends via **AWS SNS** when configured, or falls back cleanly to the local notification centre.
- **Supplier Management**: Add, edit, view, search, and delete suppliers linked directly to medicine batches.
- **Reports & Analytics**: Stock, Low-Stock, Expiry, Expired Medicine, Stock Movement, and Supplier reports with date/category filters, Chart.js analytics, and CSV & PDF exports.

---

## Quick Start (Local Development Mode — No AWS Credentials Needed)

By default (`DB_BACKEND=auto`), MediStock runs locally with **SQLite fallback** (`instance/medistock.db`) and **local alert logging** when AWS credentials are not configured.

```powershell
# 1. Activate the virtual environment
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies (if not already installed)
pip install -r requirements.txt

# 3. Run the application
python run.py
```

Open **http://127.0.0.1:5000** in your browser.

### Local Development Demo Accounts
*(Seeded ONLY when `FLASK_ENV=development` and `ENABLE_DEV_SEED=True`; never created in production.)*

| Role | Email | Password |
|---|---|---|
| **Admin** | `admin@medistock.local` | `Admin@1234` |
| **Inventory Manager** | `manager@medistock.local` | `Manager@1234` |
| **Staff** | `staff@medistock.local` | `Staff@1234` |

---

## Running Automated Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

---

## AWS Production Deployment (EC2 + DynamoDB + S3 + SNS + IAM)

Key AWS configuration & verification files:
- `aws_config.py` — Centralized Boto3 session & client factory (supports `AWS_PROFILE` locally or EC2 IAM Role in production)
- `dynamodb_setup.py` — Creates the 5 DynamoDB tables (`MediStock_Users`, `MediStock_Medicines`, `MediStock_Suppliers`, `MediStock_InventoryTransactions`, `MediStock_Notifications`) with primary keys and GSIs
- `aws_connection_test.py` — Live verification script checking AWS STS identity, DynamoDB read/write, private S3 bucket, and SNS permissions (`CONNECTED` / `NOT CONNECTED`)
- `.env.example` — Environment template (copy to `.env`; never commit `.env` or AWS keys)

See [docs/STEP_BY_STEP_DEPLOYMENT.md](docs/STEP_BY_STEP_DEPLOYMENT.md) for complete setup instructions covering:
1. Running `python dynamodb_setup.py --region ap-south-1` (or `python infrastructure/provision_aws.py`) after AWS CLI sign-in
2. Setting up the private Amazon S3 bucket & Amazon SNS topic (`MediStock-Alerts`)
3. Verifying real connectivity with `python aws_connection_test.py`
4. Attaching the least-privilege IAM Role (`infrastructure/iam/ec2_least_privilege_policy.json`) to EC2 (zero hardcoded AWS keys)
5. Deploying Flask on EC2 with Gunicorn, systemd, and Nginx
