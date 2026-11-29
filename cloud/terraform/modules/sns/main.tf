# tema sns de alertas y resumen diario, con suscripcion por correo.

resource "aws_sns_topic" "alertas" {
  name = "${var.proyecto}-alertas"
}

# la suscripcion queda pendiente hasta que se confirma desde el correo recibido
resource "aws_sns_topic_subscription" "correo" {
  topic_arn = aws_sns_topic.alertas.arn
  protocol  = "email"
  endpoint  = var.email_alertas
}
