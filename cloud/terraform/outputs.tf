# salidas del despliegue: lo que hay que copiar al fog y al frontend.

output "api_url" {
  description = "URL base de la API. Va en API_URL del fog y en VITE_API_BASE_URL del frontend."
  value       = module.api.api_url
}

output "frontend_url" {
  description = "URL del sitio estático del frontend en S3; null si frontend_publico es false."
  value       = module.s3.frontend_url
}

output "bucket_datos" {
  description = "Bucket de lotes, reportes y modelos. Aquí sube el modelo train.py --subir."
  value       = module.s3.bucket_datos
}

output "bucket_frontend" {
  description = "Bucket del sitio estático: aws s3 sync dist/ s3://<bucket_frontend>."
  value       = module.s3.bucket_frontend
}

output "dashboard_url" {
  description = "Dashboard de CloudWatch con las métricas de Lambda y API Gateway."
  value       = module.monitoring.dashboard_url
}

output "topic_alertas_arn" {
  description = "ARN del tema SNS de alertas."
  value       = module.sns.topic_arn
}
