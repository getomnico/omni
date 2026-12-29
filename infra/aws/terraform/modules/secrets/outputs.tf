output "database_password_arn" {
  description = "ARN of database password secret"
  value       = aws_secretsmanager_secret.database_password.arn
}

output "database_password" {
  description = "Database password value"
  value       = random_password.database.result
  sensitive   = true
}


output "database_service_password_arn" {
  description = "ARN of the secret with the password of the services' database login"
  value       = aws_secretsmanager_secret.database_service_password.arn
  depends_on  = [aws_secretsmanager_secret_version.database_service_password]
}

output "encryption_key_arn" {
  description = "ARN of encryption key secret"
  value       = aws_secretsmanager_secret.encryption_key.arn
}

output "encryption_salt_arn" {
  description = "ARN of encryption salt secret"
  value       = aws_secretsmanager_secret.encryption_salt.arn
}

output "service_secret_arns" {
  description = "ARNs of the secrets that identify each service, by service name"
  value       = { for name, secret in aws_secretsmanager_secret.service : name => secret.arn }
  depends_on  = [aws_secretsmanager_secret_version.service]
}

output "connector_secrets_arn" {
  description = "ARN of the secret with each connector's secret and the key they come from"
  value       = aws_secretsmanager_secret.connectors.arn
  depends_on  = [aws_secretsmanager_secret_version.connectors]
}
