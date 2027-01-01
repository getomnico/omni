locals {
  database_service_username = "${var.database_username}_service"

  database_url = "postgresql://${var.database_username}@${var.database_endpoint}:${var.database_port}/${var.database_name}?sslmode=disable"
  redis_url    = "redis://${var.redis_endpoint}:${var.redis_port}"

  connector_manager_url = "http://connector-manager.omni-${var.customer_name}.local:3004"

  otel_environment = [
    { name = "RUST_LOG", value = var.rust_log },
    { name = "OTEL_EXPORTER_OTLP_ENDPOINT", value = var.otel_endpoint },
    { name = "OTEL_DEPLOYMENT_ID", value = var.customer_name },
    { name = "OTEL_DEPLOYMENT_ENVIRONMENT", value = "production" },
    { name = "SERVICE_VERSION", value = var.service_version }
  ]

  redis_environment = [
    { name = "REDIS_URL", value = local.redis_url }
  ]

  db_environment = [
    { name = "DATABASE_HOST", value = var.database_endpoint },
    { name = "DATABASE_PORT", value = tostring(var.database_port) },
    { name = "DATABASE_NAME", value = var.database_name },
    { name = "DATABASE_USERNAME", value = local.database_service_username },
    { name = "DATABASE_SSL", value = "false" },
    { name = "DB_MAX_CONNECTIONS", value = var.db_max_connections },
    { name = "DB_ACQUIRE_TIMEOUT_SECONDS", value = var.db_acquire_timeout_seconds }
  ]

  common_environment = concat(local.db_environment, local.redis_environment, local.otel_environment)

  service_secrets = {
    for name, arn in var.service_secret_arns : name => { name = "${name}_SERVICE_SECRET", valueFrom = arn }
  }

  common_secrets = [
    { name = "DATABASE_PASSWORD", valueFrom = var.database_service_password_arn }
  ]

  connector_base_environment = concat(local.otel_environment, [
    { name = "CONNECTOR_MANAGER_URL", value = local.connector_manager_url }
  ])
}

# Migrator Task Definition
resource "aws_ecs_task_definition" "migrator" {
  family                   = "omni-${var.customer_name}-migrator"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-migrator"
    image     = "ghcr.io/${var.github_org}/omni/omni-migrator:${var.omni_version}"
    essential = true

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "migrator"
      }
    }

    # The migrator uses the admin login, and creates the one that the services use.
    environment = concat([for e in local.common_environment : e if e.name != "DATABASE_USERNAME"], [
      { name = "DATABASE_USERNAME", value = var.database_username },
      { name = "DATABASE_SERVICE_USERNAME", value = local.database_service_username }
    ])
    secrets = [
      { name = "DATABASE_PASSWORD", valueFrom = "${var.database_password_arn}:password::" },
      { name = "DATABASE_SERVICE_PASSWORD", valueFrom = var.database_service_password_arn }
    ]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-migrator"
  })
}

# Web Task Definition
resource "aws_ecs_task_definition" "web" {
  family                   = "omni-${var.customer_name}-web"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-web"
    image     = "ghcr.io/${var.github_org}/omni/omni-web:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 3000
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "web"
      }
    }

    environment = concat(local.common_environment, [
      { name = "SEARCHER_URL", value = "http://searcher.omni-${var.customer_name}.local:3001" },
      { name = "INDEXER_URL", value = "http://indexer.omni-${var.customer_name}.local:3002" },
      { name = "AI_SERVICE_URL", value = "http://ai.omni-${var.customer_name}.local:3003" },
      { name = "CONNECTOR_MANAGER_URL", value = local.connector_manager_url },
      { name = "SESSION_COOKIE_NAME", value = var.session_cookie_name },
      { name = "SESSION_DURATION_DAYS", value = var.session_duration_days },
      { name = "OMNI_DOMAIN", value = var.custom_domain },
      { name = "ORIGIN", value = local.app_url },
      { name = "APP_URL", value = local.app_url },
      { name = "TRUSTED_PROXIES", value = var.trusted_proxies },
      { name = "AI_ANSWER_ENABLED", value = var.ai_answer_enabled }
    ])

    secrets = concat(local.common_secrets, [
      local.service_secrets["WEB"],
      { name = "ENCRYPTION_KEY", valueFrom = "${var.encryption_key_arn}:key::" },
      { name = "ENCRYPTION_SALT", valueFrom = "${var.encryption_salt_arn}:salt::" }
    ])
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-web"
  })
}

# Searcher Task Definition
resource "aws_ecs_task_definition" "searcher" {
  family                   = "omni-${var.customer_name}-searcher"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-searcher"
    image     = "ghcr.io/${var.github_org}/omni/omni-searcher:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 3001
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "searcher"
      }
    }

    environment = concat(local.common_environment, [
      { name = "PORT", value = "3001" },
      { name = "AI_SERVICE_URL", value = "http://ai.omni-${var.customer_name}.local:3003" },
      { name = "SEMANTIC_SEARCH_TIMEOUT_MS", value = var.semantic_search_timeout_ms },
      { name = "RAG_CONTEXT_WINDOW", value = var.rag_context_window },
      # Storage configuration
      { name = "STORAGE_BACKEND", value = "s3" },
      { name = "S3_BUCKET", value = var.content_bucket_name },
      { name = "S3_REGION", value = var.region }
    ])

    secrets = concat(local.common_secrets, [
      local.service_secrets["SEARCHER"]
    ])
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-searcher"
  })
}

# Indexer Task Definition
resource "aws_ecs_task_definition" "indexer" {
  family                   = "omni-${var.customer_name}-indexer"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-indexer"
    image     = "ghcr.io/${var.github_org}/omni/omni-indexer:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 3002
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "indexer"
      }
    }

    environment = concat(local.common_environment, [
      { name = "PORT", value = "3002" },
      { name = "AI_SERVICE_URL", value = "http://ai.omni-${var.customer_name}.local:3003" },
      # Storage configuration
      { name = "STORAGE_BACKEND", value = "s3" },
      { name = "S3_BUCKET", value = var.content_bucket_name },
      { name = "S3_REGION", value = var.region }
    ])

    secrets = concat(local.common_secrets, [
      { name = "ENCRYPTION_KEY", valueFrom = "${var.encryption_key_arn}:key::" },
      { name = "ENCRYPTION_SALT", valueFrom = "${var.encryption_salt_arn}:salt::" }
    ])
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-indexer"
  })
}

# AI Task Definition
resource "aws_ecs_task_definition" "ai" {
  family                   = "omni-${var.customer_name}-ai"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-ai"
    image     = "ghcr.io/${var.github_org}/omni/omni-ai:${var.omni_version}"
    essential = true

    command = ["sh", "-c", "python -m uvicorn main:app --host 0.0.0.0 --port $${PORT} --workers $${AI_WORKERS:-1}"]

    portMappings = [{
      containerPort = 3003
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "ai"
      }
    }

    environment = concat(local.common_environment, [
      { name = "PORT", value = "3003" },
      { name = "SEARCHER_URL", value = "http://searcher.omni-${var.customer_name}.local:3001" },
      { name = "CONNECTOR_MANAGER_URL", value = local.connector_manager_url },
      { name = "SANDBOX_URL", value = var.sandbox_url },
      { name = "MODEL_PATH", value = "/models" },
      { name = "EMBEDDING_MODEL", value = var.embedding_model },
      { name = "EMBEDDING_MAX_MODEL_LEN", value = var.embedding_max_model_len },
      { name = "AI_WORKERS", value = var.ai_workers },
      # Storage configuration
      { name = "STORAGE_BACKEND", value = "s3" },
      { name = "S3_BUCKET", value = var.content_bucket_name },
      { name = "S3_REGION", value = var.region },
      # Batch inference configuration
      { name = "EMBEDDING_BATCH_S3_BUCKET", value = var.batch_bucket_name },
      { name = "EMBEDDING_BATCH_BEDROCK_ROLE_ARN", value = var.bedrock_batch_role_arn },
      { name = "EMBEDDING_BATCH_MIN_DOCUMENTS", value = var.embedding_batch_min_documents },
      { name = "EMBEDDING_BATCH_MAX_DOCUMENTS", value = var.embedding_batch_max_documents },
      { name = "EMBEDDING_BATCH_ACCUMULATION_TIMEOUT_SECONDS", value = var.embedding_batch_accumulation_timeout_seconds },
      { name = "EMBEDDING_BATCH_ACCUMULATION_POLL_INTERVAL", value = var.embedding_batch_accumulation_poll_interval },
      { name = "EMBEDDING_BATCH_MONITOR_POLL_INTERVAL", value = var.embedding_batch_monitor_poll_interval },
      { name = "APP_URL", value = local.app_url },
      { name = "AGENT_MAX_ITERATIONS", value = var.agent_max_iterations },
      { name = "DEFAULT_MAX_TOKENS", value = var.default_max_tokens },
      { name = "APPROVAL_TIMEOUT_SECONDS", value = var.approval_timeout_seconds }
    ])

    secrets = concat(local.common_secrets, [
      local.service_secrets["AI"],
      local.service_secrets["WEB"],
      local.service_secrets["SEARCHER"],
      local.service_secrets["CONNECTOR_MANAGER"],
      { name = "ENCRYPTION_KEY", valueFrom = "${var.encryption_key_arn}:key::" },
      { name = "ENCRYPTION_SALT", valueFrom = "${var.encryption_salt_arn}:salt::" }
    ])
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-ai"
  })
}

# Connector Manager Task Definition
resource "aws_ecs_task_definition" "connector_manager" {
  family                   = "omni-${var.customer_name}-connector-manager"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-connector-manager"
    image     = "ghcr.io/${var.github_org}/omni/omni-connector-manager:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 3004
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "connector-manager"
      }
    }

    environment = concat(local.common_environment, [
      { name = "PORT", value = "3004" },
      { name = "AI_SERVICE_URL", value = "http://ai.omni-${var.customer_name}.local:3003" },
      { name = "MAX_CONCURRENT_SYNCS", value = var.max_concurrent_syncs },
      { name = "MAX_CONCURRENT_SYNCS_PER_TYPE", value = var.max_concurrent_syncs_per_type },
      { name = "SCHEDULER_POLL_INTERVAL_SECONDS", value = var.scheduler_poll_interval_seconds },
      { name = "STALE_SYNC_TIMEOUT_MINUTES", value = var.stale_sync_timeout_minutes },
      # Storage configuration
      { name = "STORAGE_BACKEND", value = "s3" },
      { name = "S3_BUCKET", value = var.content_bucket_name },
      { name = "S3_REGION", value = var.region }
    ])

    secrets = concat(local.common_secrets, [
      local.service_secrets["CONNECTOR_MANAGER"],
      local.service_secrets["WEB"],
      local.service_secrets["AI"],
      { name = "CONNECTOR_SECRETS_KEY", valueFrom = "${var.connector_secrets_arn}:key::" },
      { name = "ENCRYPTION_KEY", valueFrom = "${var.encryption_key_arn}:key::" },
      { name = "ENCRYPTION_SALT", valueFrom = "${var.encryption_salt_arn}:salt::" }
    ])
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-connector-manager"
  })
}

# Google Connector Task Definition
resource "aws_ecs_task_definition" "google_connector" {
  count = contains(var.enabled_connectors, "google") ? 1 : 0

  family                   = "omni-${var.customer_name}-google-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-google-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-google-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4001
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "google-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4001" },
      { name = "CONNECTOR_HOST_NAME", value = "google-connector" },
      { name = "GOOGLE_MAX_AGE_DAYS", value = var.google_max_age_days },
      { name = "OMNI_DOMAIN", value = var.custom_domain },
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:google::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-google-connector"
  })
}

# Atlassian Connector Task Definition
resource "aws_ecs_task_definition" "atlassian_connector" {
  count = contains(var.enabled_connectors, "atlassian") ? 1 : 0

  family                   = "omni-${var.customer_name}-atlassian-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-atlassian-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-atlassian-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4003
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "atlassian-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4003" },
      { name = "CONNECTOR_HOST_NAME", value = "atlassian-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:atlassian::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-atlassian-connector"
  })
}

# Web Connector Task Definition
resource "aws_ecs_task_definition" "web_connector" {
  count = contains(var.enabled_connectors, "web") ? 1 : 0

  family                   = "omni-${var.customer_name}-web-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-web-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-web-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4004
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "web-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4004" },
      { name = "CONNECTOR_HOST_NAME", value = "web-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:web::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-web-connector"
  })
}

# Slack Connector Task Definition
resource "aws_ecs_task_definition" "slack_connector" {
  count = contains(var.enabled_connectors, "slack") ? 1 : 0

  family                   = "omni-${var.customer_name}-slack-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-slack-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-slack-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4002
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "slack-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4002" },
      { name = "CONNECTOR_HOST_NAME", value = "slack-connector" },
      { name = "SLACK_MAX_AGE_DAYS", value = var.slack_max_age_days }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:slack::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-slack-connector"
  })
}

# GitHub Connector Task Definition
resource "aws_ecs_task_definition" "github_connector" {
  count = contains(var.enabled_connectors, "github") ? 1 : 0

  family                   = "omni-${var.customer_name}-github-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-github-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-github-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4005
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "github-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4005" },
      { name = "CONNECTOR_HOST_NAME", value = "github-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:github::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-github-connector"
  })
}

# HubSpot Connector Task Definition
resource "aws_ecs_task_definition" "hubspot_connector" {
  count = contains(var.enabled_connectors, "hubspot") ? 1 : 0

  family                   = "omni-${var.customer_name}-hubspot-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-hubspot-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-hubspot-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4006
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "hubspot-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4006" },
      { name = "CONNECTOR_HOST_NAME", value = "hubspot-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:hubspot::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-hubspot-connector"
  })
}

# Google Ads Connector Task Definition
resource "aws_ecs_task_definition" "google_ads_connector" {
  count = contains(var.enabled_connectors, "google_ads") ? 1 : 0

  family                   = "omni-${var.customer_name}-google-ads-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-google_ads-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-google_ads-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4016
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "google-ads-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4016" },
      { name = "CONNECTOR_HOST_NAME", value = "google-ads-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:google_ads::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-google-ads-connector"
  })
}

# Microsoft Connector Task Definition
resource "aws_ecs_task_definition" "microsoft_connector" {
  count = contains(var.enabled_connectors, "microsoft") ? 1 : 0

  family                   = "omni-${var.customer_name}-microsoft-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-microsoft-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-microsoft-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4007
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "microsoft-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4007" },
      { name = "CONNECTOR_HOST_NAME", value = "microsoft-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:microsoft::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-microsoft-connector"
  })
}

# Notion Connector Task Definition
resource "aws_ecs_task_definition" "notion_connector" {
  count = contains(var.enabled_connectors, "notion") ? 1 : 0

  family                   = "omni-${var.customer_name}-notion-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-notion-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-notion-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4008
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "notion-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4008" },
      { name = "CONNECTOR_HOST_NAME", value = "notion-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:notion::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-notion-connector"
  })
}

# Fireflies Connector Task Definition
resource "aws_ecs_task_definition" "darwinbox_connector" {
  count = contains(var.enabled_connectors, "darwinbox") ? 1 : 0

  family                   = "omni-${var.customer_name}-darwinbox-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-darwinbox-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-darwinbox-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4017
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "darwinbox-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4017" },
      { name = "CONNECTOR_HOST_NAME", value = "darwinbox-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:darwinbox::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-darwinbox-connector"
  })
}

resource "aws_ecs_task_definition" "zendesk_connector" {
  count = contains(var.enabled_connectors, "zendesk") ? 1 : 0

  family                   = "omni-${var.customer_name}-zendesk-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-zendesk-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-zendesk-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4021
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "zendesk-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4021" },
      { name = "CONNECTOR_HOST_NAME", value = "zendesk-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:zendesk::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-zendesk-connector"
  })
}

resource "aws_ecs_task_definition" "fireflies_connector" {
  count = contains(var.enabled_connectors, "fireflies") ? 1 : 0

  family                   = "omni-${var.customer_name}-fireflies-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-fireflies-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-fireflies-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4009
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "fireflies-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4009" },
      { name = "CONNECTOR_HOST_NAME", value = "fireflies-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:fireflies::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-fireflies-connector"
  })
}

# IMAP Connector Task Definition
resource "aws_ecs_task_definition" "imap_connector" {
  count = contains(var.enabled_connectors, "imap") ? 1 : 0

  family                   = "omni-${var.customer_name}-imap-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-imap-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-imap-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4010
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "imap-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4010" },
      { name = "CONNECTOR_HOST_NAME", value = "imap-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:imap::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-imap-connector"
  })
}

# Linear Connector Task Definition
resource "aws_ecs_task_definition" "linear_connector" {
  count = contains(var.enabled_connectors, "linear") ? 1 : 0

  family                   = "omni-${var.customer_name}-linear-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-linear-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-linear-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4012
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "linear-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4012" },
      { name = "CONNECTOR_HOST_NAME", value = "linear-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:linear::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-linear-connector"
  })
}

# Windshift Connector Task Definition
resource "aws_ecs_task_definition" "windshift_connector" {
  count = contains(var.enabled_connectors, "windshift") ? 1 : 0

  family                   = "omni-${var.customer_name}-windshift-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-windshift-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-windshift-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4018
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "windshift-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4018" },
      { name = "CONNECTOR_HOST_NAME", value = "windshift-connector" },
      { name = "WINDSHIFT_BASE_URL", value = var.windshift_base_url },
      { name = "WINDSHIFT_INTERNAL_BASE_URL", value = var.windshift_internal_base_url }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:windshift::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-windshift-connector"
  })
}

# ClickUp Connector Task Definition
resource "aws_ecs_task_definition" "clickup_connector" {
  count = contains(var.enabled_connectors, "clickup") ? 1 : 0

  family                   = "omni-${var.customer_name}-clickup-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-clickup-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-clickup-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4011
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "clickup-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4011" },
      { name = "CONNECTOR_HOST_NAME", value = "clickup-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:clickup::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-clickup-connector"
  })
}

# Filesystem Connector Task Definition
resource "aws_ecs_task_definition" "filesystem_connector" {
  count = contains(var.enabled_connectors, "filesystem") ? 1 : 0

  family                   = "omni-${var.customer_name}-filesystem-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-filesystem-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-filesystem-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4013
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "filesystem-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4013" },
      { name = "CONNECTOR_HOST_NAME", value = "filesystem-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:filesystem::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-filesystem-connector"
  })
}

# Nextcloud Connector Task Definition
resource "aws_ecs_task_definition" "nextcloud_connector" {
  count = contains(var.enabled_connectors, "nextcloud") ? 1 : 0

  family                   = "omni-${var.customer_name}-nextcloud-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-nextcloud-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-nextcloud-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4014
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "nextcloud-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4014" },
      { name = "CONNECTOR_HOST_NAME", value = "nextcloud-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:nextcloud::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-nextcloud-connector"
  })
}

# Snowflake Connector Task Definition
resource "aws_ecs_task_definition" "snowflake_connector" {
  count = contains(var.enabled_connectors, "snowflake") ? 1 : 0

  family                   = "omni-${var.customer_name}-snowflake-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-snowflake-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-snowflake-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4020
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "snowflake-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4020" },
      { name = "CONNECTOR_HOST_NAME", value = "snowflake-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:snowflake::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-snowflake-connector"
  })
}

# Paperless Connector Task Definition
resource "aws_ecs_task_definition" "paperless_connector" {
  count = contains(var.enabled_connectors, "paperless") ? 1 : 0

  family                   = "omni-${var.customer_name}-paperless-connector"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = var.task_cpu
  memory                   = var.task_memory
  execution_role_arn       = aws_iam_role.ecs_task_execution.arn
  task_role_arn            = aws_iam_role.ecs_task.arn

  container_definitions = jsonencode([{
    name      = "omni-paperless-connector"
    image     = "ghcr.io/${var.github_org}/omni/omni-paperless-connector:${var.omni_version}"
    essential = true

    portMappings = [{
      containerPort = 4015
      protocol      = "tcp"
    }]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = var.log_group_name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "paperless-connector"
      }
    }

    environment = concat(local.connector_base_environment, [
      { name = "PORT", value = "4015" },
      { name = "CONNECTOR_HOST_NAME", value = "paperless-connector" }
    ])

    secrets = [{ name = "CONNECTOR_SECRET", valueFrom = "${var.connector_secrets_arn}:paperless::" }]
  }])

  tags = merge(local.common_tags, {
    Name = "omni-${var.customer_name}-paperless-connector"
  })
}
