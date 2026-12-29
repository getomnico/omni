resource "random_password" "database" {
  length  = 48
  special = false
  upper   = true
  lower   = true
  numeric = true
}

resource "google_secret_manager_secret" "database_password" {
  secret_id = "omni-${var.customer_name}-database-password"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "database_password" {
  secret      = google_secret_manager_secret.database_password.id
  secret_data = random_password.database.result
}


# The database login that Omni's services use. The migrator creates it.
resource "random_password" "database_service" {
  length  = 48
  special = false
}

resource "google_secret_manager_secret" "database_service_password" {
  secret_id = "omni-${var.customer_name}-database-service-password"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "database_service_password" {
  secret      = google_secret_manager_secret.database_service_password.id
  secret_data = random_password.database_service.result
}

resource "random_password" "encryption_key" {
  length           = 64
  special          = true
  upper            = true
  lower            = true
  numeric          = true
  override_special = "!@#$%^&*()-_=+[]{}|;:,.<>?"
}

resource "google_secret_manager_secret" "encryption_key" {
  secret_id = "omni-${var.customer_name}-encryption-key"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "encryption_key" {
  secret      = google_secret_manager_secret.encryption_key.id
  secret_data = random_password.encryption_key.result
}

resource "random_password" "encryption_salt" {
  length           = 32
  special          = true
  upper            = true
  lower            = true
  numeric          = true
  override_special = "!@#$%^&*()-_=+[]{}|;:,.<>?"
}

resource "google_secret_manager_secret" "encryption_salt" {
  secret_id = "omni-${var.customer_name}-encryption-salt"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "encryption_salt" {
  secret      = google_secret_manager_secret.encryption_salt.id
  secret_data = random_password.encryption_salt.result
}

# Secrets that Omni's services use to prove who they are to each other.
resource "random_password" "service" {
  for_each = toset(["WEB", "AI", "SEARCHER", "CONNECTOR_MANAGER"])

  length  = 48
  special = false
}

resource "google_secret_manager_secret" "service" {
  for_each = random_password.service

  secret_id = "omni-${var.customer_name}-service-secret-${lower(replace(each.key, "_", "-"))}"

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "service" {
  for_each = random_password.service

  secret      = google_secret_manager_secret.service[each.key].id
  secret_data = each.value.result
}
