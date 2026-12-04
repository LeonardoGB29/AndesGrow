# variables del modulo api.

variable "proyecto" {
  description = "Prefijo del nombre de la API."
  type        = string
}

variable "cors_origenes" {
  description = "Orígenes permitidos por CORS."
  type        = list(string)
}

variable "lambda_ingest_arn" {
  description = "ARN de la Lambda ingest."
  type        = string
}

variable "lambda_ingest_nombre" {
  description = "Nombre de la Lambda ingest."
  type        = string
}

variable "lambda_estado_arn" {
  description = "ARN de la Lambda estado."
  type        = string
}

variable "lambda_estado_nombre" {
  description = "Nombre de la Lambda estado."
  type        = string
}

variable "lambda_control_arn" {
  description = "ARN de la Lambda control."
  type        = string
}

variable "lambda_control_nombre" {
  description = "Nombre de la Lambda control."
  type        = string
}
