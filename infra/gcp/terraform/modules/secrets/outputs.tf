output "database_password_secret_id" {
  description = "Secret Manager secret ID for database password"
  value       = google_secret_manager_secret.database_password.secret_id
}

output "database_password" {
  description = "Database password value"
  value       = random_password.database.result
  sensitive   = true
}


output "encryption_key_secret_id" {
  description = "Secret Manager secret ID for encryption key"
  value       = google_secret_manager_secret.encryption_key.secret_id
}

output "encryption_salt_secret_id" {
  description = "Secret Manager secret ID for encryption salt"
  value       = google_secret_manager_secret.encryption_salt.secret_id
}

output "all_secret_ids" {
  description = "List of all secret IDs for IAM binding"
  value = concat([
    google_secret_manager_secret.database_password.secret_id,
    google_secret_manager_secret.encryption_key.secret_id,
    google_secret_manager_secret.encryption_salt.secret_id,
  ], [for secret in google_secret_manager_secret.service : secret.secret_id])
}

output "service_secret_ids" {
  description = "Secret Manager IDs of the secrets that identify each service, by service name"
  value       = { for name, secret in google_secret_manager_secret.service : name => secret.secret_id }
  depends_on  = [google_secret_manager_secret_version.service]
}
