# salidas del modulo mensajeria.

output "topic_telemetria_arn" {
  description = "ARN del tema donde ingest publica cada lote aceptado."
  value       = aws_sns_topic.telemetria.arn
}

output "topic_control_arn" {
  description = "ARN del tema donde la lambda control publica los comandos para los fogs."
  value       = aws_sns_topic.control.arn
}

output "colas_telemetria_arns" {
  description = "ARN de la cola de cada consumidor de telemetría (persistencia, proyeccion, notificador)."
  value       = { for clave, cola in aws_sqs_queue.telemetria : clave => cola.arn }
}

output "colas_control_arns" {
  description = "ARN de la cola de control de cada fog."
  value       = { for clave, cola in aws_sqs_queue.control : clave => cola.arn }
}

output "colas_control_urls" {
  description = "URL de la cola de control de cada fog; la lambda control la lee en nombre del fog."
  value       = { for clave, cola in aws_sqs_queue.control : clave => cola.url }
}

output "nombres_colas" {
  description = "Nombre de cada cola de trabajo (telemetría y control), para las métricas de CloudWatch."
  value = merge(
    { for clave, cola in aws_sqs_queue.telemetria : "telemetria-${clave}" => cola.name },
    { for clave, cola in aws_sqs_queue.control : "control-${clave}" => cola.name },
  )
}

output "nombres_colas_fallidas" {
  description = "Nombre de cada cola de mensajes fallidos (dlq); cualquier mensaje en ellas dispara una alarma."
  value = merge(
    { for clave, cola in aws_sqs_queue.telemetria_dlq : "telemetria-${clave}" => cola.name },
    { for clave, cola in aws_sqs_queue.control_dlq : "control-${clave}" => cola.name },
  )
}
