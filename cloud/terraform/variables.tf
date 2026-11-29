# variables de entrada del despliegue de andesgrow.

variable "region" {
  description = "Región de AWS. Learner Lab solo permite us-east-1 y us-west-2."
  type        = string
  default     = "us-east-1"
}

variable "proyecto" {
  description = "Prefijo de todos los recursos (minúsculas, dígitos y guiones)."
  type        = string
  default     = "andesgrow"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,20}$", var.proyecto))
    error_message = "proyecto debe tener de 3 a 21 caracteres: minúsculas, dígitos y guiones, empezando por letra."
  }
}

variable "lab_role_arn" {
  description = "ARN del rol LabRole de Learner Lab (IAM > Roles > LabRole). Lo usan todas las Lambdas."
  type        = string

  validation {
    condition     = can(regex("^arn:aws:iam::[0-9]{12}:role/.+$", var.lab_role_arn))
    error_message = "lab_role_arn debe tener la forma arn:aws:iam::<cuenta>:role/LabRole."
  }
}

variable "email_alertas" {
  description = "Correo que recibe las alertas y el resumen diario (hay que confirmar la suscripción de SNS)."
  type        = string

  validation {
    condition     = can(regex("^[^@ ]+@[^@ ]+[.][^@ ]+$", var.email_alertas))
    error_message = "email_alertas debe ser un correo válido."
  }
}

variable "api_key" {
  description = "Clave que el fog envía en el header x-api-key de las rutas POST."
  type        = string
  sensitive   = true

  validation {
    condition     = length(var.api_key) >= 16
    error_message = "api_key debe tener al menos 16 caracteres."
  }
}

variable "cors_origenes" {
  description = "Orígenes permitidos por CORS. Las rutas GET son públicas, por eso el valor por defecto es *."
  type        = list(string)
  default     = ["*"]
}

variable "retencion_logs_dias" {
  description = "Días de retención de los logs de las Lambdas en CloudWatch."
  type        = number
  default     = 7
}

variable "cultivo" {
  description = "Cultivo que usa POST /decidir (experimento E1): palta, vid o citrico."
  type        = string
  default     = "palta"

  validation {
    condition     = contains(["palta", "vid", "citrico"], var.cultivo)
    error_message = "cultivo debe ser palta, vid o citrico."
  }
}

variable "et0_mm_dia" {
  description = "Evapotranspiración de referencia (mm por día) que usa POST /decidir. 5.2 es el promedio anual de Arequipa."
  type        = number
  default     = 5.2
}

variable "hora_resumen_local" {
  description = "Hora de Lima (0 a 23) a partir de la cual se envía el resumen diario por SNS."
  type        = number
  default     = 7

  validation {
    condition     = var.hora_resumen_local >= 0 && var.hora_resumen_local <= 23 && floor(var.hora_resumen_local) == var.hora_resumen_local
    error_message = "hora_resumen_local debe ser un entero entre 0 y 23."
  }
}
