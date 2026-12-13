# Event-Driven, Scalable Image Processing Microservice on AWS

A production-ready, serverless image processing pipeline built with **Terraform**, **Python 3.12**, and **GitHub Actions CI/CD + DevSecOps**, designed around **AWS Solutions Architect – Associate (SAA-C03)** best practices for security, resilience, high performance, and cost optimization.

When a user uploads an image to the **Raw S3 Bucket**, an S3 Event Notification publishes the event to an **Amazon SQS Standard Queue**, decoupling ingestion from compute. An **AWS Lambda** function polls SQS in batches with partial batch failure reporting (`ReportBatchItemFailures`), strips sensitive EXIF/GPS metadata, generates **multi-variant outputs** in memory with **Pillow** (a watermarked `800px` **WebP** image and a `200x200` square **JPEG thumbnail**), writes both variants to a separate **Processed S3 Bucket**, and records structured metadata in **Amazon DynamoDB**. Poison messages (such as corrupted files) are retried up to 3 times before moving to a **Dead-Letter Queue (DLQ)**, triggering a **CloudWatch Metric Alarm**, an **Amazon SNS** email notification, and real-time observability in a **CloudWatch Dashboard**.

---

## Architecture Overview

```mermaid
flowchart LR
    User["User / Client App"] -->|"1. Upload Raw Image"| RawS3["Raw S3 Bucket\n(SSE-S3, Block Public Access,\n30d -> GLACIER_IR)"]
    RawS3 -->|"2. s3:ObjectCreated:*"| SQS["Main SQS Standard Queue\n(Visibility Timeout: 180s,\nmaxReceiveCount: 3)"]
    SQS -->|"3. Event Source Mapping\n(Batch Size: 5,\nReportBatchItemFailures)"| Lambda["AWS Lambda\n(Python 3.12, x86_64,\n512 MB, 30s Timeout)"]

    Lambda -->|"4a. EXIF Strip + Watermark:\nprocessed/<name>.webp"| ProcessedS3["Processed S3 Bucket\n(WebP + 200x200 Thumbnails)"]
    Lambda -->|"4b. Center-Crop 200x200:\nthumbnails/<name>.jpg"| ProcessedS3
    Lambda -->|"4c. Write Metadata:\nKeys, Sizes, Flags"| DynamoDB["Amazon DynamoDB\n(ImageMetadata, PAY_PER_REQUEST,\nPITR Enabled)"]
    Lambda -->|"Logs (14d) & Metrics"| CW["CloudWatch Logs &\nDashboard"]

    SQS -->|"5a. Failure Path:\nAfter 3 Failed Attempts"| DLQ["SQS Dead-Letter Queue\n(14d Retention)"]
    DLQ -->|"5b. ApproximateNumberOfMessagesVisible >= 1"| CWAlarm["CloudWatch Metric Alarm\n(Period: 60s, Eval: 1)"]
    CWAlarm -->|"5c. Trigger Notification"| SNS["Amazon SNS Topic"]
    SNS -->|"5d. Alert Email"| Ops["Operations Email\n(var.alert_email)"]
```

---

## Key Image Processing Features

All transformations run strictly in memory (`io.BytesIO`) using **Pillow** with zero temporary disk writes and zero extra third-party dependencies:

1. **Multi-Variant Output (WebP Optimization + 200×200 Thumbnail)**
   - **Main WebP Variant (`processed/<name>.webp`)**: Resized proportionally to `MAX_DIMENSION x MAX_DIMENSION` (`800x800` by default) and encoded as WebP (`quality=85, method=4`), typically reducing payload size by ~30%+ compared to JPEG.
   - **Square Thumbnail (`thumbnails/<name>.jpg`)**: Center-cropped `200x200` thumbnail generated via `ImageOps.fit` (`quality=85, optimize=True`) for fast gallery/UI previews.
   - Both variants are uploaded to `PROCESSED_BUCKET` and tracked in DynamoDB (`processedKey`, `thumbnailKey`, `processedSizeBytes`, `thumbnailSizeBytes`, `thumbnailDimensions`).
2. **Privacy EXIF Stripping & Subtle Corner Watermark**
   - **EXIF Orientation + Metadata Stripping**: `ImageOps.exif_transpose` preserves camera orientation before rebuilding the image from raw pixel bytes (`Image.frombytes`), stripping all sensitive EXIF, GPS, XMP, and ICC metadata.
   - **Configurable Corner Watermark**: Renders a semi-transparent bottom-right text watermark (configured via `WATERMARK_TEXT`, defaulting to `"AWS Serverless Pipeline"` in Terraform and `"Processed by AWS Serverless"` in the handler) using `ImageDraw` and `ImageFont.load_default()`.
   - Records `exifStripped = True` and `watermarked = True` in the `ImageMetadata` DynamoDB item.

---

## Core Components

| AWS Service | Resource / Identifier | Role in Architecture | Key Configuration |
| :--- | :--- | :--- | :--- |
| **Amazon S3 (Raw)** | `aws_s3_bucket.raw` (`<project_name>-raw-images-<hex>`) | Ingestion bucket for original uploaded images | Block all 4 public access settings, SSE-S3 (`AES256`) + Bucket Key, `force_destroy = true`, 30-day lifecycle transition to `GLACIER_IR`, S3-to-SQS notification on `s3:ObjectCreated:*` |
| **Amazon S3 (Processed)** | `aws_s3_bucket.processed` (`<project_name>-processed-images-<hex>`) | Isolated destination bucket preventing recursive Lambda loops | Block all 4 public access settings, SSE-S3 (`AES256`) + Bucket Key, `force_destroy = true`, stores `processed/<name>.webp` & `thumbnails/<name>.jpg` |
| **Amazon SQS (Main)** | `aws_sqs_queue.main` (`<project_name>-queue`) | Decouples S3 uploads from Lambda concurrency spikes and buffers bursts | Standard queue (required by S3 Event Notifications), `visibility_timeout_seconds = 180` (6× Lambda timeout), SQS-managed SSE, Redrive Policy (`maxReceiveCount = 3`), Queue Policy restricted by `aws:SourceArn` |
| **Amazon SQS (DLQ)** | `aws_sqs_queue.dlq` (`<project_name>-dlq`) | Captures poison pills / unprocessable payloads for inspection | Standard queue, `message_retention_seconds = 1209600` (14 days), SQS-managed SSE |
| **AWS Lambda** | `aws_lambda_function.processor` (`<project_name>-processor`) | Serverless compute that strips EXIF, watermarks, and generates WebP + thumbnail variants | Python 3.12 (`x86_64`), 512 MB RAM, 30s timeout, `dist/lambda.zip` with `manylinux2014_x86_64` Pillow wheel, `WATERMARK_TEXT` env var, SQS Event Source Mapping (`batch_size = 5`, `ReportBatchItemFailures`) |
| **Amazon DynamoDB** | `aws_dynamodb_table.image_metadata` (`ImageMetadata`) | Stores per-image variants, sizes, and privacy/watermark flags | `PAY_PER_REQUEST` (On-Demand), Partition Key `imageId` (`S`), Point-in-Time Recovery (PITR) enabled, Server-Side Encryption enabled |
| **AWS IAM** | `aws_iam_role.lambda_exec` | Least-privilege execution role for Lambda | `AWSLambdaBasicExecutionRole` + inline policy scoped strictly to `s3:GetObject` (Raw), `s3:PutObject` (Processed), `sqs:ReceiveMessage`/`DeleteMessage`/`GetQueueAttributes` (Main Queue), and `dynamodb:PutItem` (`ImageMetadata`) |
| **Amazon CloudWatch** | Log Group, DLQ Alarm & `aws_cloudwatch_dashboard.pipeline` | Centralized logs, DLQ alerting, and 3-widget operational dashboard | Log group `/aws/lambda/<project_name>-processor` (14-day retention); DLQ Alarm (`>= 1` visible message); Dashboard (`<project_name>-dashboard`) tracking Invocations/Errors, Duration (`p50`/`p95`/`Maximum`), and SQS/DLQ depth |
| **Amazon SNS** | `aws_sns_topic.dlq_alerts` | Fan-out notification channel for DLQ alerts | Email subscription to `var.alert_email` |

---

## End-to-End Execution Flow

### Happy Path (Valid Image)
1. **Upload**: A client uploads a valid image (e.g., `uploads/sample-photo.jpg`) to the **Raw S3 Bucket**.
2. **Event Notification**: Amazon S3 emits an `s3:ObjectCreated:*` event to the **Main SQS Standard Queue** (authorized via the queue policy checking `aws:SourceArn`).
3. **Batch Polling**: AWS Lambda polls SQS in batches of up to **5 messages** with `ReportBatchItemFailures` enabled.
4. **In-Memory Processing**:
   - The handler parses the SQS message body, skips any `s3:TestEvent` setup payloads, and URL-decodes the S3 key using `urllib.parse.unquote_plus`.
   - It streams the raw image bytes from S3 into an in-memory `io.BytesIO` buffer.
   - **Pillow** applies `ImageOps.exif_transpose`, strips all EXIF/GPS metadata, generates a watermarked `800px` **WebP** variant (`processed/<name>.webp`), and center-crops a `200x200` **JPEG thumbnail** (`thumbnails/<name>.jpg`).
5. **Persistence**:
   - Both variants are uploaded to the **Processed S3 Bucket**.
   - A metadata record (`imageId`, `sourceBucket`, `sourceKey`, `processedKey`, `thumbnailKey`, `originalSizeBytes`, `processedSizeBytes`, `thumbnailSizeBytes`, `originalDimensions`, `processedDimensions`, `thumbnailDimensions`, `format="WEBP"`, `exifStripped=True`, `watermarked=True`, `status="PROCESSED"`, `processedAt`) is written to **ImageMetadata** in DynamoDB.
6. **Acknowledgement**: Lambda returns `{"batchItemFailures": []}`, and SQS deletes the processed message from the queue.

### Failure Path (Corrupted / Poison Message)
1. **Upload**: A corrupted file or non-image file renamed to `.jpg` (e.g., `uploads/corrupt.jpg`) is uploaded to the **Raw S3 Bucket**.
2. **Processing Error**: Pillow raises an exception when attempting to decode the bytes in memory.
3. **Partial Batch Isolation**: The Lambda handler logs the full traceback to CloudWatch Logs and adds only that message's `messageId` to `batchItemFailures`. Healthy messages in the same batch are still deleted and never reprocessed.
4. **Visibility Timeout & Retries**: The failed message remains on the Main SQS Queue until the **180-second visibility timeout** expires, then is retried.
5. **Dead-Letter Queue Redrive**: After **3 failed receive attempts** (`maxReceiveCount = 3`), SQS moves the message into the **Dead-Letter Queue** (`14-day` retention).
6. **Alerting & Observability**: Within 60 seconds, the **CloudWatch Metric Alarm** detects `ApproximateNumberOfMessagesVisible >= 1` on the DLQ, updates the **CloudWatch Dashboard**, and publishes an alert to the **SNS Topic**, delivering an email notification to `var.alert_email`.

---

## CI/CD & DevSecOps Pipeline

Automated via [`.github/workflows/ci-cd.yml`](.github/workflows/ci-cd.yml) on every `pull_request` and `push` to `main`:

- **Job 1 — `ci-and-security` (PRs & Pushes):**
  - Runs unit tests with `pytest -v tests/` (covering multi-variant WebP + 200×200 thumbnail output, EXIF stripping, corner watermarking, corrupted payloads, `s3:TestEvent`, and URL-decoded keys).
  - Runs Python SAST scanning via `bandit -r src/ -ll`.
  - Validates IaC formatting and configuration (`terraform fmt -check -recursive terraform/`, `terraform init -backend=false`, `terraform validate`).
  - Scans Terraform templates with `aquasecurity/tfsec-action@v1.0.3`.
- **Job 2 — `build-and-deploy` (`push` to `main` only, after `ci-and-security` passes):**
  - Packages `dist/lambda.zip` using `scripts/build_lambda.sh` (`manylinux2014_x86_64` Pillow wheel).
  - Authenticates to AWS via `aws-actions/configure-aws-credentials@v4`.
  - Runs `terraform init`, `terraform plan`, and `terraform apply -auto-approve`.

### Required GitHub Repository Secrets

Configure the following under **Settings → Secrets and variables → Actions**:

| Secret Name | Required | Description |
| :--- | :--- | :--- |
| `AWS_ACCESS_KEY_ID` | Yes | IAM access key ID with permissions to provision the stack |
| `AWS_SECRET_ACCESS_KEY` | Yes | Corresponding IAM secret access key |
| `ALERT_EMAIL` | Yes | Email address for SNS DLQ alarm notifications |
| `AWS_REGION` | Optional | Target AWS region (defaults to `us-east-1` if omitted) |

---

## SAA-C03 Well-Architected Alignment

- **Security (30%)**: Least-privilege IAM policy with zero wildcard resources, all 4 S3 Block Public Access flags, SSE-S3 / SQS-managed SSE / DynamoDB encryption at rest, SQS policy scoped by `aws:SourceArn`, EXIF/GPS privacy stripping, and automated Bandit + tfsec gates in CI.
- **Resilience (26%)**: SQS decoupling, separate Raw/Processed buckets preventing recursive triggers, `ReportBatchItemFailures` batch isolation, `6×` visibility timeout (`180s` vs `30s`), 3-retry DLQ with CloudWatch + SNS alerts, and DynamoDB PITR.
- **High Performance (24%)**: Horizontal serverless scaling, pure in-memory Pillow processing (`io.BytesIO`), cached `boto3` clients, 512 MB Lambda vCPU allocation, WebP compression, and SQS batching (`batch_size = 5`).
- **Cost Optimization (20%)**: 100% pay-per-use serverless stack eligible for **$0.00/month** under the AWS Free Tier—see [`docs/cost-estimate.md`](docs/cost-estimate.md) for the full service-by-service breakdown and cost hygiene controls.

---

## Project Structure

```text
aws-image-processing-microservice/
├── .github/
│   └── workflows/
│       └── ci-cd.yml        # GitHub Actions CI, Bandit/tfsec DevSecOps & Terraform CD
├── docs/
│   └── cost-estimate.md     # Service-by-service AWS Free Tier ($0.00/mo) cost analysis
├── terraform/
│   ├── main.tf              # AWS provider, version constraints & default dev tags
│   ├── variables.tf         # region, project_name, alert_email, max_dimension, watermark_text
│   ├── s3.tf                # Raw & Processed buckets, encryption, lifecycle, notifications
│   ├── sqs.tf               # Main Standard queue, DLQ, redrive policy, S3-to-SQS policy
│   ├── dynamodb.tf          # ImageMetadata table (PAY_PER_REQUEST, PITR)
│   ├── iam.tf               # Least-privilege Lambda execution role & inline policy
│   ├── lambda.tf            # Lambda function & SQS Event Source Mapping
│   ├── monitoring.tf        # CloudWatch Log Group, Dashboard, DLQ Alarm, SNS Topic & Sub
│   └── outputs.tf           # Bucket names, Queue URLs, DynamoDB, Lambda ARN, Dashboard URL
├── src/
│   ├── handler.py           # Lambda entrypoint (WebP, 200x200 thumb, EXIF strip, watermark)
│   └── requirements.txt     # Pillow, boto3
├── tests/
│   └── test_handler.py      # Pytest unit tests with unittest.mock
├── scripts/
│   ├── build_lambda.sh      # Packages handler + Linux-compatible Pillow wheel into zip
│   └── test_pipeline.sh     # Uploads a valid image and a corrupted .jpg via AWS CLI
└── README.md                # Architecture, CI/CD, monitoring, deploy, demo & cleanup
```

---

## Prerequisites & Deployment Guide

### Prerequisites
- **Terraform** `>= 1.5.0`
- **AWS CLI v2** configured with credentials (`aws configure`)
- **Python 3.12** & **pip** (with `Pillow` installed locally if running `test_pipeline.sh` or `pytest`)
- **Bash** environment (Linux, macOS, or Windows Git Bash / WSL)

### Step 1: Run Unit Tests Locally (Optional)
```bash
cd aws-image-processing-microservice
pip install Pillow boto3 pytest
pytest -v tests/
```

### Step 2: Build the Lambda Deployment Package
Package `src/handler.py` along with the AWS Lambda Linux (`manylinux2014_x86_64`, Python 3.12) compatible Pillow wheel into `dist/lambda.zip`:

```bash
chmod +x scripts/build_lambda.sh scripts/test_pipeline.sh
./scripts/build_lambda.sh
```

### Step 3: Initialize and Deploy Infrastructure with Terraform
```bash
cd terraform
terraform init
terraform plan -var="alert_email=you@example.com"
terraform apply -var="alert_email=you@example.com"
```

> **Optional Variables:**
> - `region` (default: `us-east-1`)
> - `project_name` (default: `image-processing`)
> - `max_dimension` (default: `800`)
> - `watermark_text` (default: `"AWS Serverless Pipeline"`)

### Step 4: Confirm the SNS Email Subscription
After `terraform apply` completes, check the inbox for the email address you supplied in `alert_email`. Open the **AWS Notification - Subscription Confirmation** email and click **Confirm subscription** so DLQ alarms can be delivered.

---

## Live Demo & Verification

Run the automated end-to-end test script from the project root. It reads the Terraform outputs, generates a valid `1600x1200` JPEG (`sample-photo.jpg`) and a corrupted fake JPEG (`corrupt.jpg`), and uploads both to the Raw S3 Bucket:

```bash
./scripts/test_pipeline.sh
```

### Manual AWS CLI & Dashboard Verification

1. **Verify the processed WebP image and 200×200 JPEG thumbnail in S3** (available within seconds):
   ```bash
   PROCESSED_BUCKET=$(terraform -chdir=terraform output -raw processed_bucket_name)
   aws s3 ls "s3://${PROCESSED_BUCKET}/processed/" --human-readable
   aws s3 ls "s3://${PROCESSED_BUCKET}/thumbnails/" --human-readable
   ```

2. **Verify the metadata item in DynamoDB**:
   ```bash
   DYNAMODB_TABLE=$(terraform -chdir=terraform output -raw dynamodb_table_name)
   aws dynamodb scan --table-name "${DYNAMODB_TABLE}"
   ```
   You should see an item with `status = "PROCESSED"`, `format = "WEBP"`, `exifStripped = true`, `watermarked = true`, `processedKey = "processed/sample-photo.webp"`, and `thumbnailKey = "thumbnails/sample-photo.jpg"`.

3. **Open the CloudWatch Dashboard**:
   ```bash
   terraform -chdir=terraform output -raw cloudwatch_dashboard_url
   ```
   Open the printed URL in the AWS Console to monitor **Lambda Invocations & Errors**, **Lambda Duration (`p50` / `p95` / `Maximum`)**, and **SQS Main Queue & DLQ Visible Messages**.

4. **Verify the CloudWatch Logs for the Lambda execution**:
   ```bash
   LAMBDA_NAME=$(terraform -chdir=terraform output -raw lambda_function_name)
   aws logs tail "/aws/lambda/${LAMBDA_NAME}" --since 10m
   ```

5. **Verify the Dead-Letter Queue (DLQ) after 3 failed retries** (allow ~9–10 minutes for `3 × 180s` visibility timeouts):
   ```bash
   DLQ_URL=$(terraform -chdir=terraform output -raw dlq_url)
   aws sqs get-queue-attributes \
     --queue-url "${DLQ_URL}" \
     --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible
   ```
   Once `ApproximateNumberOfMessages` reaches `1`, the CloudWatch Alarm transitions to `ALARM` state and sends an alert email via SNS.

---

## Cleanup

Because both S3 buckets are configured with `force_destroy = true`, Terraform will cleanly remove all bucket objects, queues, DynamoDB tables, IAM roles, CloudWatch dashboard/logs/alarms, and the Lambda function:

```bash
cd terraform
terraform destroy -var="alert_email=you@example.com"
```
