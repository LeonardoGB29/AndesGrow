# salidas del modulo lambdas, indexadas por ingest, estado, reporte, persistencia,
# proyeccion, notificador y control.

output "arns" {
  description = "ARN de cada Lambda."
  value       = { for clave, funcion in aws_lambda_function.funcion : clave => funcion.arn }
}

output "grupos_logs" {
  description = "Nombre del grupo de logs de cada Lambda."
  value       = { for clave, grupo in aws_cloudwatch_log_group.lambda : clave => grupo.name }
}

output "nombres" {
  description = "Nombre de cada Lambda."
  value       = { for clave, funcion in aws_lambda_function.funcion : clave => funcion.function_name }
}

output "roles" {
  description = "ARN del rol IAM de cada Lambda."
  value       = { for clave, rol in aws_iam_role.lambda : clave => rol.arn }
}
