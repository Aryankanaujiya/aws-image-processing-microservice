# AWS Cost Estimate & Free Tier Hygiene

This microservice is architected on a **100% serverless, pay-per-use** stack so development, portfolio demos, and low-to-moderate workloads operate at **$0.00/month** within the **AWS Free Tier** (and incur negligible cost beyond it).

## Monthly Cost Breakdown (AWS Free Tier)

| AWS Service | Configuration in This Project | AWS Free Tier Allowance | Estimated Demo / Dev Usage | Estimated Monthly Cost |
| :--- | :--- | :--- | :--- | :--- |
| **Amazon S3** | 2 buckets (`raw` + `processed`), SSE-S3 (`AES256`), 30-day `GLACIER_IR` lifecycle on Raw | 5 GB Standard storage, 20,000 `GET`, 2,000 `PUT` requests/month (12-month Free Tier) | < 100 MB stored, < 500 `PUT`/`GET` requests | **$0.00** |
| **Amazon SQS** | Standard queue + Standard DLQ, SQS-managed SSE | 1,000,000 requests/month (Always Free) | < 1,000 requests | **$0.00** |
| **AWS Lambda** | Python 3.12 (`x86_64`), 512 MB RAM, in-memory `io.BytesIO` processing | 1,000,000 requests + 400,000 GB-seconds/month (Always Free) | < 500 invocations (~250 GB-seconds) | **$0.00** |
| **Amazon DynamoDB** | `ImageMetadata`, `PAY_PER_REQUEST`, PITR | 25 GB storage, 25 WCU + 25 RCU equivalent (~200M requests/month Always Free for provisioned; PITR billed per GB only when data > 0) | < 1 MB metadata, < 500 writes | **$0.00** |
| **Amazon CloudWatch** | 1 Log Group (14-day retention), 1 DLQ Metric Alarm, 1 Dashboard (`<project_name>-dashboard`) | 5 GB log ingestion/storage, 10 custom metrics/alarms, 3 dashboards (up to 50 metrics each) per month (Always Free) | < 10 MB logs, 1 alarm, 1 dashboard (6 metrics) | **$0.00** |
| **Amazon SNS** | 1 Topic + 1 Email subscription | 1,000 email notifications/month (Always Free) | < 20 alert emails | **$0.00** |
| **Total** | | | | **$0.00 / month** |

## Cost Hygiene Controls Built Into Terraform

1. **Zero Idle Compute**: No NAT Gateways, Application Load Balancers, EC2 instances, or RDS databases are provisioned.
2. **SSE-S3 (`AES256`) Instead of KMS CMK**: Avoids the \$1.00/month per-key KMS CMK charge while preserving encryption at rest across S3, SQS, and DynamoDB.
3. **30-Day Lifecycle Tiering**: Raw uploads automatically transition to **Glacier Instant Retrieval (`GLACIER_IR`)** after 30 days, and incomplete multipart uploads are aborted after 7 days.
4. **WebP Output Compression**: Converting main images to WebP reduces Processed S3 storage and downstream data transfer by ~30%+ compared to JPEG.
5. **14-Day Log Retention**: Prevents unbounded CloudWatch Logs storage accumulation.
6. **Clean Teardown**: Both S3 buckets set `force_destroy = true` so `terraform destroy` removes all resources cleanly without leaving orphaned storage.
