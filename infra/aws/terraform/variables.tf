# Required Variables
variable "customer_name" {
  description = "Customer name for resource naming (e.g., acme-corp)"
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9-]+$", var.customer_name))
    error_message = "Customer name must contain only lowercase letters, numbers, and hyphens."
  }
}

variable "github_org" {
  description = "GitHub organization for container images (e.g., omni-platform)"
  type        = string
}

# The release's Terraform package sets this to its own version, so each upgrade changes the images.
# That is what makes terraform apply run the migrations and restart every service and connector.
variable "omni_version" {
  description = "Omni version to run, such as 0.2.6. Leave it unset to run the version this package came with"
  type        = string
  default     = "latest"
}

# Optional Variables with Defaults
variable "region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Environment (production, staging, development)"
  type        = string
  default     = "production"

  validation {
    condition     = contains(["production", "staging", "development"], var.environment)
    error_message = "Environment must be one of: production, staging, development."
  }
}

# Database Configuration
variable "database_name" {
  description = "PostgreSQL database name"
  type        = string
  default     = "omni"
}

variable "database_username" {
  description = "PostgreSQL master username"
  type        = string
  default     = "omni"
}

# ParadeDB Configuration
variable "paradedb_instance_type" {
  description = "EC2 instance type for ParadeDB"
  type        = string
  default     = "t3.small"
}

variable "paradedb_volume_size" {
  description = "EBS volume size in GB for ParadeDB data"
  type        = number
  default     = 50
}

variable "paradedb_container_image" {
  description = "Docker image for ParadeDB"
  type        = string
  default     = "paradedb/paradedb:0.24.0-pg17"
}

# Cache Configuration
variable "redis_node_type" {
  description = "ElastiCache Redis node type"
  type        = string
  default     = "cache.t3.micro"
}

variable "redis_engine_version" {
  description = "Redis engine version"
  type        = string
  default     = "7.1"
}

# ECS Configuration
variable "ecs_task_cpu" {
  description = "ECS task CPU units (256, 512, 1024, 2048, 4096)"
  type        = string
  default     = "512"

  validation {
    condition     = contains(["256", "512", "1024", "2048", "4096"], var.ecs_task_cpu)
    error_message = "ECS task CPU must be one of: 256, 512, 1024, 2048, 4096."
  }
}

variable "ecs_task_memory" {
  description = "ECS task memory in MB"
  type        = string
  default     = "1024"
}

variable "ecs_desired_count" {
  description = "Desired number of ECS tasks per service"
  type        = number
  default     = 1
}

# Load Balancer Configuration
variable "ssl_certificate_arn" {
  description = "ARN of ACM certificate for HTTPS (leave empty for HTTP-only)"
  type        = string
  default     = ""
}

variable "custom_domain" {
  description = "Custom domain for the application (e.g., demo.getomni.co)"
  type        = string
}

variable "alb_deletion_protection" {
  description = "Enable deletion protection for ALB"
  type        = bool
  default     = false
}

# Monitoring Configuration
variable "log_retention_days" {
  description = "CloudWatch Logs retention in days"
  type        = number
  default     = 30
}

# AI Service Configuration
variable "embedding_model" {
  description = "Embedding model name"
  type        = string
  default     = "jina-embeddings-v3"
}

variable "embedding_max_model_len" {
  description = "Maximum model input length for embeddings"
  type        = string
  default     = "8192"
}

variable "ai_workers" {
  description = "Number of AI service workers"
  type        = string
  default     = "1"
}

# Batch Embedding Configuration
variable "embedding_batch_min_documents" {
  description = "Minimum documents before triggering batch embedding"
  type        = string
  default     = "100"
}

variable "embedding_batch_max_documents" {
  description = "Maximum documents per batch embedding job"
  type        = string
  default     = "50000"
}

variable "embedding_batch_accumulation_timeout_seconds" {
  description = "Timeout in seconds for batch embedding accumulation"
  type        = string
  default     = "300"
}

variable "embedding_batch_accumulation_poll_interval" {
  description = "Poll interval in seconds for batch embedding accumulation"
  type        = string
  default     = "10"
}

variable "embedding_batch_monitor_poll_interval" {
  description = "Poll interval in seconds for batch embedding job monitoring"
  type        = string
  default     = "30"
}

# Searcher Configuration
variable "semantic_search_timeout_ms" {
  description = "Timeout in milliseconds for semantic search"
  type        = string
  default     = "5000"
}

variable "rag_context_window" {
  description = "Number of context chunks for RAG"
  type        = string
  default     = "2"
}

# Connector Manager Configuration
variable "max_concurrent_syncs" {
  description = "Maximum concurrent connector syncs"
  type        = string
  default     = "10"
}

variable "max_concurrent_syncs_per_type" {
  description = "Maximum concurrent syncs per connector type"
  type        = string
  default     = "3"
}

variable "scheduler_poll_interval_seconds" {
  description = "Scheduler poll interval in seconds"
  type        = string
  default     = "60"
}

variable "stale_sync_timeout_minutes" {
  description = "Timeout in minutes for stale syncs"
  type        = string
  default     = "10"
}

# Google Connector Configuration
variable "google_max_age_days" {
  description = "Maximum age in days for Google documents"
  type        = string
  default     = "730"
}

# Slack Connector Configuration
variable "slack_max_age_days" {
  description = "Maximum age in days for Slack messages on first sync"
  type        = string
  default     = "730"
}

# Common Service Configuration
variable "rust_log" {
  description = "Rust log level"
  type        = string
  default     = "info"
}

variable "db_max_connections" {
  description = "Maximum database connections per service"
  type        = string
  default     = "10"
}

variable "db_acquire_timeout_seconds" {
  description = "Database connection acquire timeout in seconds"
  type        = string
  default     = "3"
}

variable "session_cookie_name" {
  description = "Session cookie name"
  type        = string
  default     = "auth-session"
}

variable "session_duration_days" {
  description = "Session duration in days"
  type        = string
  default     = "7"
}

variable "ai_answer_enabled" {
  description = "Enable AI answer feature"
  type        = string
  default     = "true"
}

# Networking Configuration
variable "vpc_cidr" {
  description = "CIDR block for VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "enabled_connectors" {
  description = "List of connectors to deploy (e.g. [\"google\", \"google_ads\", \"slack\", \"web\"])"
  type        = list(string)
  default     = ["web"]
}

variable "windshift_base_url" {
  description = "Public Windshift base URL used by the Windshift connector"
  type        = string
  default     = ""
}

variable "windshift_internal_base_url" {
  description = "Optional private route to the Windshift server for server-to-server traffic (WINDSHIFT_INTERNAL_BASE_URL)"
  type        = string
  default     = ""
}

variable "sandbox_url" {
  description = "URL of the sandbox service for code execution (leave empty to disable)"
  type        = string
  default     = ""
}

variable "default_max_tokens" {
  description = "Default maximum output tokens per LLM response; lowered automatically for models with a smaller limit"
  type        = string
  default     = "32768"
}

variable "agent_max_iterations" {
  description = "Maximum iterations for AI agent loops"
  type        = string
  default     = "50"
}

variable "approval_timeout_seconds" {
  description = "Timeout in seconds for agent approval requests"
  type        = string
  default     = "600"
}
