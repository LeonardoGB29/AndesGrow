# variables del modulo mensajeria.

variable "proyecto" {
  description = "Prefijo de los nombres de temas y colas."
  type        = string
}

variable "fog_ids" {
  description = "Nodos fog que tienen cola de control. Cada uno debe usar su FOG_ID en el fog."
  type        = list(string)

  validation {
    condition     = length(var.fog_ids) > 0 && alltrue([for fog in var.fog_ids : can(regex("^[a-z0-9][a-z0-9-]{1,30}$", fog))])
    error_message = "fog_ids necesita al menos un fog; cada uno de 2 a 31 caracteres: minúsculas, dígitos y guiones."
  }
}

variable "intentos_maximos" {
  description = "Veces que una cola de telemetría entrega un mensaje antes de pasarlo a su cola de mensajes fallidos."
  type        = number
  default     = 5
}
