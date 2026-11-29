# salidas del modulo eventbridge.

output "regla_arn" {
  description = "ARN de la regla horaria."
  value       = aws_cloudwatch_event_rule.reporte.arn
}
