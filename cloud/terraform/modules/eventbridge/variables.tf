# variables del modulo eventbridge.

variable "proyecto" {
  description = "Prefijo del nombre de la regla."
  type        = string
}

variable "lambda_reporte_arn" {
  description = "ARN de la lambda reporte."
  type        = string
}

variable "lambda_reporte_nombre" {
  description = "Nombre de la lambda reporte."
  type        = string
}
