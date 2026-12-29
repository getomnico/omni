locals {
  secret_ids = concat([
    google_secret_manager_secret.database_password.secret_id,
    google_secret_manager_secret.database_service_password.secret_id,
    google_secret_manager_secret.encryption_key.secret_id,
    google_secret_manager_secret.encryption_salt.secret_id,
    google_secret_manager_secret.connector_secrets_key.secret_id,
    ],
    [for secret in google_secret_manager_secret.service : secret.secret_id],
    [for secret in google_secret_manager_secret.connector : secret.secret_id],
  )
}

resource "google_secret_manager_secret_iam_member" "cloud_run_secret_access" {
  for_each  = toset(local.secret_ids)
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${var.cloud_run_sa_email}"
}
