# variables del modulo s3.

variable "proyecto" {
  description = "Prefijo de los nombres de los buckets."
  type        = string
}

variable "frontend_publico" {
  description = "true crea el sitio estático y la política de lectura anónima del frontend; false deja el bucket privado."
  type        = bool
}
