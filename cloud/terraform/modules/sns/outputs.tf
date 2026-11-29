# salidas del modulo sns.

output "topic_arn" {
  description = "ARN del tema de alertas."
  value       = aws_sns_topic.alertas.arn
}
