# MediStock — Team of 4 Integration Guide

## Overview of Responsibilities
| Member | Role | Primary Folders |
|---|---|---|
| **Member 1** | Frontend & Dashboard | `app/templates/`, `app/static/` |
| **Member 2** | Flask Backend & App Logic | `app/__init__.py`, `app/routes/`, `app/stock_monitoring/`, `app/expiry_monitoring/` |
| **Member 3** | Cognito Auth & DynamoDB | `app/auth/`, `app/database/` |
| **Member 4** | EC2, S3, IAM, SNS, Lambda & Deployment | `app/aws_services/`, `app/notifications/`, `lambda_functions/`, `infrastructure/` |

---

## Step-by-Step Integration Workflow

### Member 3 (Cognito + DynamoDB) — Foundation First
1. Provision the Cognito User Pool (`MediStock-UserPool`) with `Admin` and `Staff` groups and the 4 DynamoDB tables (`MediStock_Users`, `MediStock_Medicines`, `MediStock_InventoryActivities`, `MediStock_Notifications`).
2. Share `COGNITO_USER_POOL_ID`, `COGNITO_APP_CLIENT_ID`, and table names via `.env` (never commit `.env` to Git!).
3. Verify token validation in `app/auth/token_verifier.py` and DynamoDB repositories in `app/database/`.

### Member 4 (S3, SNS, IAM, Lambda, EventBridge, EC2)
1. Create the private S3 bucket (with Public Access Block ON), SNS topic (`MediStock-Alerts`), and CloudWatch Log Group (`/medistock/application`).
2. Deploy `lambda_functions/stock_expiry_monitor.py` and attach the daily EventBridge schedule (`cron(0 2 * * ? *)`).
3. Attach `MediStock-EC2-Role` (using `infrastructure/iam/ec2_least_privilege_policy.json`) to the EC2 instance so no static AWS keys exist on the server.
4. Deploy with `infrastructure/ec2/deploy_ec2.sh` (Gunicorn + Nginx + Certbot HTTPS).

### Member 2 (Flask Backend & Monitoring Logic)
1. Connect route blueprints (`auth_routes.py`, `medicine_routes.py`, `monitoring_routes.py`, `report_routes.py`, `dashboard_routes.py`, `user_routes.py`).
2. Enforce `@login_required` and `@admin_required` on private pages and APIs.
3. Enforce expired-medicine dispensing block (`is_dispensable`) and deduplicated low-stock SNS triggers.

### Member 1 (Frontend & Dashboard UI)
1. Build responsive Bootstrap 5 templates with the blue-and-white medical theme in `app/templates/` and `app/static/css/style.css`.
2. Wire Chart.js graphs in `app/static/js/charts.js` to the live `chart_data` JSON returned from DynamoDB.
3. Verify mobile sidebar toggle, search/filter forms, and flash alerts across all 15 pages.
