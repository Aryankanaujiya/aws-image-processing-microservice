# -----------------------------------------------------------------------------
# Dead-Letter Queue (Standard SQS, 14-day retention)
# -----------------------------------------------------------------------------
resource "aws_sqs_queue" "dlq" {
  name                      = "${var.project_name}-dlq"
  message_retention_seconds = 1209600 # 14 days
  sqs_managed_sse_enabled   = true
}

# -----------------------------------------------------------------------------
# Main Processing Queue (Standard SQS - required for S3 Event Notifications)
# Visibility timeout = 180s (6x Lambda 30s timeout) per AWS best practices
# -----------------------------------------------------------------------------
resource "aws_sqs_queue" "main" {
  name                       = "${var.project_name}-queue"
  visibility_timeout_seconds = 180
  message_retention_seconds  = 345600 # 4 days
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = 3
  })
}

# -----------------------------------------------------------------------------
# SQS Queue Policy allowing only the Raw S3 Bucket to publish ObjectCreated events
# -----------------------------------------------------------------------------
data "aws_iam_policy_document" "sqs_allow_s3" {
  statement {
    sid     = "AllowRawS3BucketSendMessage"
    effect  = "Allow"
    actions = ["sqs:SendMessage"]

    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com"]
    }

    resources = [aws_sqs_queue.main.arn]

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_s3_bucket.raw.arn]
    }
  }
}

resource "aws_sqs_queue_policy" "allow_s3" {
  queue_url = aws_sqs_queue.main.id
  policy    = data.aws_iam_policy_document.sqs_allow_s3.json
}
