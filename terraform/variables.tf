variable "region" {
  description = "AWS region where all microservice resources will be provisioned."
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Prefix used for naming AWS resources and tagging."
  type        = string
  default     = "image-processing"

  validation {
    condition     = can(regex("^[a-z0-9-]+$", var.project_name))
    error_message = "project_name must contain only lowercase alphanumeric characters and hyphens."
  }
}

variable "alert_email" {
  description = "Email address subscribed to the SNS topic for Dead-Letter Queue CloudWatch alarm notifications."
  type        = string

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alert_email))
    error_message = "alert_email must be a valid email address."
  }
}

variable "max_dimension" {
  description = "Maximum width or height (in pixels) for resized images while preserving aspect ratio."
  type        = number
  default     = 800

  validation {
    condition     = var.max_dimension >= 64 && var.max_dimension <= 4096
    error_message = "max_dimension must be between 64 and 4096 pixels."
  }
}

variable "watermark_text" {
  description = "Text rendered as a subtle semi-transparent bottom-right watermark on processed WebP images."
  type        = string
  default     = "AWS Serverless Pipeline"
}
