output "raw_bucket_name" {
  description = "Name of the S3 bucket for raw image uploads."
  value       = aws_s3_bucket.raw.bucket
}

output "processed_bucket_name" {
  description = "Name of the S3 bucket for resized and compressed images."
  value       = aws_s3_bucket.processed.bucket
}

output "main_queue_url" {
  description = "URL of the main SQS Standard queue."
  value       = aws_sqs_queue.main.url
}

output "dlq_url" {
  description = "URL of the SQS Dead-Letter Queue."
  value       = aws_sqs_queue.dlq.url
}

output "dynamodb_table_name" {
  description = "Name of the DynamoDB ImageMetadata table."
  value       = aws_dynamodb_table.image_metadata.name
}

output "lambda_function_arn" {
  description = "ARN of the image processing Lambda function."
  value       = aws_lambda_function.processor.arn
}

output "lambda_function_name" {
  description = "Name of the image processing Lambda function."
  value       = aws_lambda_function.processor.function_name
}

output "sns_topic_arn" {
  description = "ARN of the SNS topic receiving DLQ CloudWatch alarm notifications."
  value       = aws_sns_topic.dlq_alerts.arn
}

output "cloudwatch_dashboard_url" {
  description = "AWS Console URL for the CloudWatch monitoring dashboard."
  value       = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards:name=${aws_cloudwatch_dashboard.pipeline.dashboard_name}"
}
