output "database_password_secret_id" {
  description = "Secret Manager secret ID for database password"
  value       = google_secret_manager_secret.database_password.secret_id
}

output "database_password" {
  description = "Database password value"
  value       = random_password.database.result
  sensitive   = true
}


output "database_service_password_secret_id" {
  description = "Secret Manager ID of the password of the services' database login"
  value       = google_secret_manager_secret.database_service_password.secret_id
  depends_on  = [google_secret_manager_secret_version.database_service_password]
}

output "encryption_key_secret_id" {
  description = "Secret Manager secret ID for encryption key"
  value       = google_secret_manager_secret.encryption_key.secret_id
}

output "encryption_salt_secret_id" {
  description = "Secret Manager secret ID for encryption salt"
  value       = google_secret_manager_secret.encryption_salt.secret_id
}

output "service_secret_ids" {
  description = "Secret Manager IDs of the secrets that identify each service, by service name"
  value       = { for name, secret in google_secret_manager_secret.service : name => secret.secret_id }
  depends_on  = [google_secret_manager_secret_version.service]
}
