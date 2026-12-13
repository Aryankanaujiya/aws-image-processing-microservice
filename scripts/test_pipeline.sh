#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TERRAFORM_DIR="${PROJECT_ROOT}/terraform"
TMP_DIR="$(mktemp -d)"

cleanup() {
  rm -rf "${TMP_DIR}"
}
trap cleanup EXIT

PYTHON_BIN="python3"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi

echo "Reading Terraform outputs from ${TERRAFORM_DIR}..."
RAW_BUCKET="$(terraform -chdir="${TERRAFORM_DIR}" output -raw raw_bucket_name)"
PROCESSED_BUCKET="$(terraform -chdir="${TERRAFORM_DIR}" output -raw processed_bucket_name)"
DLQ_URL="$(terraform -chdir="${TERRAFORM_DIR}" output -raw dlq_url)"
DYNAMODB_TABLE="$(terraform -chdir="${TERRAFORM_DIR}" output -raw dynamodb_table_name)"

SAMPLE_JPG="${TMP_DIR}/sample-photo.jpg"
CORRUPT_JPG="${TMP_DIR}/corrupt.jpg"

echo "Generating valid test JPEG (1600x1200) using Python + Pillow..."
"${PYTHON_BIN}" - "${SAMPLE_JPG}" <<'EOF'
import sys
from PIL import Image, ImageDraw

output_path = sys.argv[1]
img = Image.new("RGB", (1600, 1200), color=(24, 90, 157))
draw = ImageDraw.Draw(img)
draw.rectangle([100, 100, 1500, 1100], outline=(255, 255, 255), width=12)
draw.ellipse([500, 300, 1100, 900], fill=(67, 206, 162))
img.save(output_path, format="JPEG", quality=95)
EOF

echo "Generating corrupted fake JPEG..."
echo "not an image" > "${CORRUPT_JPG}"

echo "Uploading valid image to s3://${RAW_BUCKET}/uploads/sample-photo.jpg..."
aws s3 cp "${SAMPLE_JPG}" "s3://${RAW_BUCKET}/uploads/sample-photo.jpg"

echo "Uploading corrupted image to s3://${RAW_BUCKET}/uploads/corrupt.jpg..."
aws s3 cp "${CORRUPT_JPG}" "s3://${RAW_BUCKET}/uploads/corrupt.jpg"

cat <<EOF

Uploads complete!
Note: The valid image processes within a few seconds, while the corrupted image
takes ~9+ minutes (3 SQS retries x 180s visibility timeout) before landing in the DLQ
and triggering the CloudWatch Alarm -> SNS email alert.

Run the following commands to verify the pipeline:

1. Check the processed WebP image and 200x200 JPEG thumbnail in S3:
   aws s3 ls s3://${PROCESSED_BUCKET}/processed/ --human-readable
   aws s3 ls s3://${PROCESSED_BUCKET}/thumbnails/ --human-readable

2. Inspect metadata stored in DynamoDB:
   aws dynamodb scan --table-name ${DYNAMODB_TABLE}

3. Check the Dead-Letter Queue message count (after 3 failed retries):
   aws sqs get-queue-attributes \\
     --queue-url ${DLQ_URL} \\
     --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible
EOF
