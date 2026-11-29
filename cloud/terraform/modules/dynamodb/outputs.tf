# salidas del modulo dynamodb: nombres de las tablas para las lambdas.

output "tabla_lotes" {
  description = "Nombre de la tabla de lotes."
  value       = aws_dynamodb_table.lotes.name
}

output "tabla_estado" {
  description = "Nombre de la tabla de estado de kits."
  value       = aws_dynamodb_table.estado_kits.name
}

output "tabla_series" {
  description = "Nombre de la tabla de series."
  value       = aws_dynamodb_table.series.name
}
