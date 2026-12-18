# MediStock — Step-by-Step Guide to Connect Your Website to AWS

This beginner-friendly guide explains how to connect your existing **MediStock** website (`http://127.0.0.1:5000`) to real **AWS Cloud Services** (`DynamoDB`, `S3`, `SNS`, `Cognito`, `IAM`, `Lambda`, `EventBridge`, `CloudWatch`, and `EC2`).

---

## Step 1: Connect Your Computer to Your AWS Account (IAM + AWS CLI)
1. Sign in to the **AWS Management Console** in your browser.
2. Open **IAM -> Users -> Create user** (for example, `medistock-dev`).
3. Attach the required permissions (or `AdministratorAccess` for initial college setup), then open **Security credentials -> Create access key -> Command Line Interface (CLI)**.
4. Open **Windows PowerShell** and run:
   ```powershell
   aws configure
   ```
   Enter your **Access Key ID**, **Secret Access Key**, region **`ap-south-1`**, and output format **`json`**.
   *(Or run `aws login` if your account uses AWS browser login.)*
5. Confirm it works:
   ```powershell
   aws sts get-caller-identity
   ```
   It must print your AWS `Account` number.

---

## Step 2: Create Your 5 Amazon DynamoDB Tables
Run the setup script from `C:\Users\potta\.gemini\antigravity\scratch\medistock`:
```powershell
.\.venv\Scripts\python.exe dynamodb_setup.py --region ap-south-1
```
This creates all 5 On-Demand (`PAY_PER_REQUEST`) tables with backups (PITR):
1. `MediStock_Users` (`user_id` HASH, `GSI_UserEmail` on `email`)
2. `MediStock_Medicines` (`medicine_id` HASH)
3. `MediStock_Suppliers` (`supplier_id` HASH)
4. `MediStock_InventoryTransactions` (`movement_id` HASH, `GSI_RecentMovements`)
5. `MediStock_Notifications` (`notification_id` HASH, `GSI_RecentNotifications`)

*(Or run `.\.venv\Scripts\python.exe infrastructure\provision_aws.py --region ap-south-1 --alert-email your@email.com` to create DynamoDB, private S3, SNS, Cognito, CloudWatch, Lambda, EventBridge, and EC2 IAM all in one step.)*

---

## Step 3: Create Your Private Amazon S3 Bucket
1. In AWS Console, open **S3 -> Create bucket**.
2. Choose a globally unique name (for example, `medistock-files-yourname-2026`) in region `ap-south-1`.
3. Keep **Block all public access** checked (`ON`) and enable **Server-side encryption (SSE-S3 / AES256)**.
4. MediStock stores medicine images, invoices, and CSV/PDF reports privately in this bucket and opens them only via short-lived pre-signed URLs.

---

## Step 4: Create Your Amazon SNS Topic & Email Subscription
1. Open **AWS Console -> Simple Notification Service (SNS) -> Topics -> Create topic**.
2. Select **Standard**, name it `MediStock-Alerts`, and click **Create topic**.
3. Copy the **Topic ARN** (e.g. `arn:aws:sns:ap-south-1:<ACCOUNT_ID>:MediStock-Alerts`).
4. Click **Create subscription**, select **Protocol: Email**, enter your email address, and click **Confirm subscription** in the confirmation email AWS sends you.

---

## Step 5: Configure `.env` (Never Commit `.env` to GitHub)
Copy `.env.example` to `.env` inside `C:\Users\potta\.gemini\antigravity\scratch\medistock` and set:
```env
FLASK_ENV=production
SECRET_KEY=<long-random-secret-key>
SESSION_COOKIE_SECURE=False
CSRF_ENABLED=True

# Enable Amazon Cognito (or set AUTH_BACKEND=local to use DynamoDB hashed-password login)
AUTH_BACKEND=cognito
COGNITO_USER_POOL_ID=<your-pool-id>
COGNITO_APP_CLIENT_ID=<your-client-id>

# Switch database from local SQLite to AWS DynamoDB
DB_BACKEND=dynamodb
USE_AWS_DYNAMODB=True
ENABLE_DEV_SEED=False

AWS_REGION=ap-south-1
DYNAMODB_USERS_TABLE=MediStock_Users
DYNAMODB_MEDICINES_TABLE=MediStock_Medicines
DYNAMODB_SUPPLIERS_TABLE=MediStock_Suppliers
DYNAMODB_TRANSACTIONS_TABLE=MediStock_InventoryTransactions
DYNAMODB_NOTIFICATIONS_TABLE=MediStock_Notifications

S3_BUCKET_NAME=<your-private-s3-bucket-name>
SNS_TOPIC_ARN=<your-sns-topic-arn>
ENABLE_CLOUDWATCH_LOGGING=True
```

---

## Step 6: Verify Real AWS Connectivity
Run the live verification script:
```powershell
.\.venv\Scripts\python.exe aws_connection_test.py
```
Confirm every service prints **`[CONNECTED]`** (`STS`, `DYNAMODB`, `S3`, `SNS`).

---

## Step 7: Run Locally & Deploy to Amazon EC2
1. Restart your website locally:
   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```
   Open **http://127.0.0.1:5000** and test Login/Register, Add/Edit/Delete Medicine, S3 Image & Invoice Upload/Download, Stock In/Out, Suppliers, Low-Stock/Expiry Alerts, and `/api/aws-status`.
2. For public EC2 hosting, launch an Ubuntu EC2 instance with the `MediStock-EC2-InstanceProfile` IAM role (`infrastructure/iam/ec2_least_privilege_policy.json`), copy the repo and `.env` (with `SESSION_COOKIE_SECURE=True` once HTTPS is enabled) to `/opt/medistock`, and run:
   ```bash
   bash infrastructure/ec2/deploy_ec2.sh
   ```
