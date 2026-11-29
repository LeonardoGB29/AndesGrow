# salidas del modulo s3.

output "bucket_datos" {
  description = "Nombre del bucket de datos."
  value       = aws_s3_bucket.datos.bucket
}

output "bucket_datos_arn" {
  description = "ARN del bucket de datos, para limitar las políticas IAM de las Lambdas."
  value       = aws_s3_bucket.datos.arn
}

output "bucket_frontend" {
  description = "Nombre del bucket del frontend."
  value       = aws_s3_bucket.frontend.bucket
}

output "frontend_url" {
  description = "URL del sitio estático, o null si frontend_publico es false."
  value       = var.frontend_publico ? "http://${aws_s3_bucket_website_configuration.frontend[0].website_endpoint}" : null
}
