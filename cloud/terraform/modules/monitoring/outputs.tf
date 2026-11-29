# salidas del modulo monitoring.

output "dashboard_url" {
  description = "Enlace directo al dashboard en la consola de CloudWatch."
  value       = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards:name=${aws_cloudwatch_dashboard.principal.dashboard_name}"
}
