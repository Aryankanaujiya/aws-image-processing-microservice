locals {
  lambda_function_name = "${var.project_name}-processor"
  lambda_zip_path      = "${path.module}/../dist/lambda.zip"
}

resource "aws_lambda_function" "processor" {
  function_name = local.lambda_function_name
  role          = aws_iam_role.lambda_exec.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.12"
  architectures = ["x86_64"]
  memory_size   = 512
  timeout       = 30

  filename         = local.lambda_zip_path
  source_code_hash = filebase64sha256(local.lambda_zip_path)

  environment {
    variables = {
      PROCESSED_BUCKET = aws_s3_bucket.processed.bucket
      DYNAMODB_TABLE   = aws_dynamodb_table.image_metadata.name
      MAX_DIMENSION    = tostring(var.max_dimension)
      WATERMARK_TEXT   = var.watermark_text
    }
  }

  depends_on = [
    aws_cloudwatch_log_group.lambda_logs,
    aws_iam_role_policy_attachment.lambda_basic_execution,
    aws_iam_role_policy.lambda_least_privilege,
  ]
}

resource "aws_lambda_event_source_mapping" "sqs_trigger" {
  event_source_arn        = aws_sqs_queue.main.arn
  function_name           = aws_lambda_function.processor.arn
  batch_size              = 5
  function_response_types = ["ReportBatchItemFailures"]
}
