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
  description = "Nombre de cada Lambda, indexado por ingest, estado, reporte, persistencia, proyeccion, notificador y control."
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

variable "nombres_colas" {
  description = "Nombre de cada cola de trabajo (telemetría y control), para el dashboard."
  type        = map(string)
}

variable "nombres_colas_fallidas" {
  description = "Nombre de cada cola de mensajes fallidos (dlq); cada una tiene su alarma."
  type        = map(string)
}
