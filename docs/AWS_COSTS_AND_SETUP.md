# MediStock — Expected AWS Charges & Setup Checklist

Before creating any AWS resources, please review the expected monthly costs for a college/demo workload:

| AWS Service | Configuration | Estimated Monthly Cost (Within Free Tier) | Estimated Monthly Cost (Outside Free Tier) |
|---|---|---|---|
| **Amazon Cognito** | 1 User Pool, email verification, < 100 users | **$0.00** (Free tier covers 10,000+ MAUs) | **$0.00** |
| **Amazon DynamoDB** | 4 tables (`PAY_PER_REQUEST`) + PITR continuous backup | **~$0.01 – $0.25** (PITR is ~$0.20/GB-mo) | **~$0.10 – $0.50** |
| **Amazon S3** | 1 private bucket (< 1 GB docs & PDF/CSV reports) | **$0.00 – $0.05** | **~$0.05** |
| **Amazon SNS** | Email alerts (< 1,000 emails/month) | **$0.00** | **$0.00** |
| **AWS Lambda** | 1 Python function, 128 MB, 1 run/day | **$0.00** (1M free requests/mo) | **$0.00** |
| **Amazon EventBridge** | 1 daily cron rule (`cron(0 2 * * ? *)`) | **$0.00** | **$0.00** |
| **Amazon CloudWatch** | `/medistock/application` (30-day retention, < 5 GB) | **$0.00** | **~$0.10** |
| **Amazon EC2** | 1x `t2.micro` or `t3.micro` + 8 GB EBS + Public IPv4 | **~$3.60** (EC2 hours free 750h/mo; Public IPv4 is $0.005/hr = ~$3.60/mo) | **~$12.00 – $14.00** |
| **Total Estimate** | Full 24/7 Cloud Deployment | **~$3.65 – $4.00 / month** | **~$12.50 – $15.00 / month** |

> **Cost-Saving Tip:** Stop (do not terminate) the EC2 instance when not demonstrating your project to avoid compute charges, and remember to delete all test resources after your college evaluation ends.

## Prerequisites Needed Before Provisioning
1. **Install AWS CLI v2** (`winget install Amazon.AWSCLI`) and configure an IAM user with least-privilege permissions (`aws configure`).
2. **Optional:** Install **Git** (`winget install Git.Git`) for team collaboration across the 4 members.
3. **Confirm Approval** to create the AWS resources above using `infrastructure/provision_aws.py`.
