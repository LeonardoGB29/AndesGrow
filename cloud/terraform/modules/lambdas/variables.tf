# variables del modulo lambdas.

variable "proyecto" {
  description = "Prefijo de los nombres de las funciones."
  type        = string
}

variable "ruta_lambdas" {
  description = "Carpeta con el código de las Lambdas (cloud/lambdas)."
  type        = string
}

variable "retencion_logs_dias" {
  description = "Días de retención de los grupos de logs."
  type        = number
}

variable "api_key" {
  description = "Clave del header x-api-key que valida la Lambda ingest."
  type        = string
  sensitive   = true
}

variable "tabla_lotes" {
  description = "Nombre de la tabla de lotes."
  type        = string
}

variable "tabla_estado" {
  description = "Nombre de la tabla de estado de kits."
  type        = string
}

variable "tabla_series" {
  description = "Nombre de la tabla de series."
  type        = string
}

variable "arns_tablas" {
  description = "ARN de las tablas, indexado por lotes, estado y series."
  type        = map(string)
}

variable "bucket_datos" {
  description = "Nombre del bucket de datos."
  type        = string
}

variable "bucket_datos_arn" {
  description = "ARN del bucket de datos."
  type        = string
}

variable "topic_alertas_arn" {
  description = "ARN del tema SNS de alertas."
  type        = string
}

variable "cultivo" {
  description = "Cultivo que usa POST /decidir."
  type        = string
}

variable "et0_mm_dia" {
  description = "Evapotranspiración de referencia que usa POST /decidir."
  type        = number
}

variable "hora_resumen_local" {
  description = "Hora de Lima desde la que se envía el resumen diario."
  type        = number
}
