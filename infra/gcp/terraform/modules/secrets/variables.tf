variable "customer_name" {
  description = "Customer name for resource naming"
  type        = string
}

variable "environment" {
  description = "Environment (production, staging, development)"
  type        = string
  default     = "production"
}

variable "database_username" {
  description = "PostgreSQL master username"
  type        = string
  default     = "omni"
}

variable "cloud_run_sa_email" {
  description = "Cloud Run service account that reads the secrets"
  type        = string
}

variable "enabled_connectors" {
  description = "Connectors to create secrets for"
  type        = list(string)
}
