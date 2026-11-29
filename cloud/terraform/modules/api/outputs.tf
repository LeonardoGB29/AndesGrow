# salidas del modulo api.

output "api_url" {
  description = "URL base de la API (stage por defecto, sin prefijo de ruta)."
  value       = aws_apigatewayv2_api.http.api_endpoint
}

output "api_id" {
  description = "Identificador de la API, dimensión de sus métricas."
  value       = aws_apigatewayv2_api.http.id
}
