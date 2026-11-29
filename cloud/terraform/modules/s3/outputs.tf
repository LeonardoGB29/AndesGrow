# salidas del modulo s3.

output "bucket_datos" {
  description = "Nombre del bucket de datos."
  value       = aws_s3_bucket.datos.bucket
}

output "bucket_frontend" {
  description = "Nombre del bucket del frontend."
  value       = aws_s3_bucket.frontend.bucket
}

output "frontend_url" {
  description = "URL del sitio estático."
  value       = "http://${aws_s3_bucket_website_configuration.frontend.website_endpoint}"
}
