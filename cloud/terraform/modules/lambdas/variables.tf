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
  description = "Clave del header x-api-key que valida ingest y las rutas del fog de control."
  type        = string
  sensitive   = true
}

variable "admin_key" {
  description = "Clave del header x-api-key de las rutas de administración del control plane."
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

variable "tabla_fogs" {
  description = "Nombre de la tabla de fogs (control plane)."
  type        = string
}

variable "arns_tablas" {
  description = "ARN de las tablas, indexado por lotes, estado, series y fogs."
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

variable "topic_telemetria_arn" {
  description = "ARN del tema SNS donde ingest publica cada lote aceptado."
  type        = string
}

variable "topic_control_arn" {
  description = "ARN del tema SNS de comandos para los fogs."
  type        = string
}

variable "colas_telemetria_arns" {
  description = "ARN de la cola de cada consumidor de telemetría, indexado por persistencia, proyeccion y notificador."
  type        = map(string)
}

variable "colas_control_arns" {
  description = "ARN de la cola de control de cada fog."
  type        = map(string)
}

variable "colas_control_urls" {
  description = "URL de la cola de control de cada fog."
  type        = map(string)
}
