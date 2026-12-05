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

output "tabla_fogs" {
  description = "Nombre de la tabla de fogs (control plane)."
  value       = aws_dynamodb_table.fogs.name
}

output "arns" {
  description = "ARN de cada tabla, indexado por lotes, estado, series y fogs. Lo usan las políticas IAM de las Lambdas."
  value = {
    lotes  = aws_dynamodb_table.lotes.arn
    estado = aws_dynamodb_table.estado_kits.arn
    series = aws_dynamodb_table.series.arn
    fogs   = aws_dynamodb_table.fogs.arn
  }
}
