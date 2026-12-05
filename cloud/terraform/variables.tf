# variables de entrada del despliegue de andesgrow en la cuenta propia de aws.
# las claves api_key y admin_key no son variables: se leen de ssm
# (/andesgrow/api_key y /andesgrow/admin_key).

variable "cuenta_aws" {
  description = "Id de la cuenta de AWS donde se despliega. El proveedor rechaza credenciales de cualquier otra cuenta."
  type        = string
  default     = "205930638888"

  validation {
    condition     = can(regex("^[0-9]{12}$", var.cuenta_aws))
    error_message = "cuenta_aws debe tener 12 dígitos."
  }
}

variable "region" {
  description = "Región de AWS. Debe coincidir con la del backend (backend.tf) y con la del parámetro de SSM."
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

variable "email_alertas" {
  description = "Correo que recibe las alertas y el resumen diario (hay que confirmar la suscripción de SNS)."
  type        = string

  validation {
    condition     = can(regex("^[^@ ]+@[^@ ]+[.][^@ ]+$", var.email_alertas))
    error_message = "email_alertas debe ser un correo válido."
  }
}

variable "frontend_publico" {
  description = "true publica el bucket del frontend como sitio estático con lectura anónima. false lo deja privado (sin política pública ni sitio web) y el frontend corre en local; usar false si la cuenta bloquea el acceso público de S3."
  type        = bool
  default     = true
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

variable "fog_ids" {
  description = "Nodos fog con cola de control. Cada FOG_ID del fog debe estar en la lista; agregar uno crea su cola y su suscripción (con el filtro por fog_id)."
  type        = list(string)
  default     = ["pi-01"]
}
