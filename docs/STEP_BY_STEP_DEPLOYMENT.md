# MediStock AWS Cloud Setup & EC2 Deployment Guide

This guide explains how to configure **Amazon DynamoDB**, **Amazon SNS**, **AWS IAM Roles**, and **Amazon EC2** for MediStock in production.

> **Important:** Local development uses SQLite fallback automatically without AWS credentials. AWS integration becomes active only after you provision the AWS resources below and configure your EC2 environment.

---

## 1. DynamoDB Table Design & Setup

MediStock uses 5 DynamoDB tables (On-Demand `PAY_PER_REQUEST` capacity):

| Table Name | Partition Key | Global Secondary Index (GSI) | Purpose |
|---|---|---|---|
| `MediStock_Users` | `user_id` (S) | — | User profiles, hashed passwords, roles, alert prefs |
| `MediStock_Medicines` | `medicine_id` (S) | — | Medicine batch inventory & thresholds |
| `MediStock_Suppliers` | `supplier_id` (S) | — | Supplier directory linked to batches |
| `MediStock_StockMovements` | `movement_id` (S) | `GSI_RecentMovements` (`entity_type` HASH, `movement_date` RANGE) | Audit trail of all IN/OUT/ADJUST movements |
| `MediStock_Notifications` | `notification_id` (S) | `GSI_RecentNotifications` (`entity_type` HASH, `notification_date` RANGE) | Low-stock & expiry alerts + deduplication |

### Provision Automatically (Optional Script)
After configuring AWS CLI (`aws configure`) with an operator account:
```bash
python infrastructure/provision_aws.py --region ap-south-1 --alert-email pharmacy-alerts@yourhospital.org
```

Or create tables manually in **AWS Console -> DynamoDB -> Create table** using the exact table names and keys above.

---

## 2. Amazon SNS Topic Setup (Email / SMS Alerts)

1. Open **AWS Console -> Simple Notification Service (SNS) -> Topics -> Create topic**.
2. Choose **Standard**, name it `MediStock-Alerts`, and click **Create topic**.
3. Copy the **Topic ARN** (e.g. `arn:aws:sns:ap-south-1:YOUR_ACCOUNT_ID:MediStock-Alerts`).
4. Click **Create subscription**:
   - **Protocol:** `Email` (or `SMS` for mobile alerts)
   - **Endpoint:** your pharmacy manager's email address or phone number (`+91...`)
5. For Email subscriptions, open the confirmation email and click **Confirm subscription**.

---

## 3. Least-Privilege AWS IAM Role for EC2

Never store `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` in code or `.env` on EC2. Instead:
1. Open **AWS Console -> IAM -> Policies -> Create policy -> JSON**.
2. Paste `infrastructure/iam/ec2_least_privilege_policy.json` (replacing `${AWS_REGION}` and `${AWS_ACCOUNT_ID}`).
3. Create an **IAM Role** for **AWS service -> EC2**, attach that policy, and name it `MediStock-EC2-Role`.
4. Attach `MediStock-EC2-Role` to your EC2 instance (**Actions -> Security -> Modify IAM role**).

---

## 4. EC2 Deployment (Ubuntu 24.04 + Gunicorn + Nginx)

1. Launch an **Ubuntu 24.04 LTS** EC2 instance (`t2.micro` or `t3.small`) with Security Group allowing:
   - `22` (SSH from your IP)
   - `80` / `443` (HTTP/HTTPS)
2. SSH into the instance and install system packages:
   ```bash
   sudo apt update && sudo apt install -y python3-pip python3-venv nginx git
   ```
3. Clone/upload the project to `/opt/medistock` and set up the virtual environment:
   ```bash
   cd /opt/medistock
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
4. Create `/opt/medistock/.env` for production:
   ```env
   FLASK_ENV=production
   SECRET_KEY=<generate-64-char-random-hex>
   SESSION_COOKIE_SECURE=True
   CSRF_ENABLED=True
   DB_BACKEND=dynamodb
   USE_AWS_DYNAMODB=True
   ENABLE_DEV_SEED=False
   AWS_REGION=ap-south-1
   SNS_TOPIC_ARN=arn:aws:sns:ap-south-1:<ACCOUNT_ID>:MediStock-Alerts
   ENABLE_CLOUDWATCH_LOGGING=True
   ```
5. Configure systemd (`infrastructure/ec2/medistock.service`) and Nginx (`infrastructure/ec2/nginx_medistock.conf`):
   ```bash
   sudo cp infrastructure/ec2/medistock.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now medistock
   sudo cp infrastructure/ec2/nginx_medistock.conf /etc/nginx/sites-available/medistock
   sudo ln -sf /etc/nginx/sites-available/medistock /etc/nginx/sites-enabled/medistock
   sudo nginx -t && sudo systemctl restart nginx
   ```
6. Verify health endpoint:
   ```bash
   curl http://127.0.0.1/health
   ```
