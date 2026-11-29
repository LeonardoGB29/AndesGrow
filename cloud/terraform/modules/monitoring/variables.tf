# variables del modulo monitoring.

variable "proyecto" {
  description = "Prefijo de los nombres del dashboard y la alarma."
  type        = string
}

variable "region" {
  description = "Región de las métricas."
  type        = string
}

variable "nombres_lambdas" {
  description = "Nombre de cada Lambda, indexado por ingest, estado y reporte."
  type        = map(string)
}

variable "grupos_logs" {
  description = "Nombre del grupo de logs de cada Lambda, indexado igual que nombres_lambdas."
  type        = map(string)
}

variable "api_id" {
  description = "Identificador de la HTTP API."
  type        = string
}

variable "topic_alertas_arn" {
  description = "ARN del tema SNS que recibe la alarma."
  type        = string
}
