locals {
  database_service_username = "${var.database_username}_service"
}

resource "google_cloud_run_v2_job" "migrator" {
  name     = "omni-${var.customer_name}-migrator"
  location = var.region

  template {
    template {
      service_account = var.cloud_run_sa_email

      vpc_access {
        connector = var.vpc_connector_id
        egress    = "PRIVATE_RANGES_ONLY"
      }

      containers {
        image = "ghcr.io/${var.github_org}/omni/omni-migrator:${var.omni_version}"

        resources {
          limits = {
            cpu    = "1"
            memory = "512Mi"
          }
        }

        dynamic "env" {
          for_each = {
            DATABASE_HOST             = var.database_host
            DATABASE_PORT             = tostring(var.database_port)
            DATABASE_NAME             = var.database_name
            DATABASE_USERNAME         = var.database_username
            DATABASE_SERVICE_USERNAME = local.database_service_username
            # A new database server takes a few minutes to start.
            DATABASE_WAIT_SECONDS = "600"
            DATABASE_SSL          = "false"
            REDIS_URL             = var.redis_url
          }
          content {
            name  = env.key
            value = env.value
          }
        }

        env {
          name = "DATABASE_SERVICE_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = var.database_service_password_secret_id
              version = "latest"
            }
          }
        }

        env {
          name = "DATABASE_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = var.database_password_secret_id
              version = "latest"
            }
          }
        }
      }

      max_retries = 1
      timeout     = "900s"
    }
  }
}

resource "null_resource" "run_migrations" {
  triggers = {
    job_id = google_cloud_run_v2_job.migrator.id
    image  = google_cloud_run_v2_job.migrator.template[0].template[0].containers[0].image
    # Runs it again on installs from before the services had their own login.
    database_service_username = local.database_service_username
  }

  provisioner "local-exec" {
    command = <<-EOT
      gcloud run jobs execute ${google_cloud_run_v2_job.migrator.name} \
        --region=${var.region} \
        --project=${var.project_id} \
        --wait
    EOT
  }
}
