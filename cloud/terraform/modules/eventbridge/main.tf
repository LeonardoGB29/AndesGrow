# regla de eventbridge que invoca la lambda reporte cada hora.

resource "aws_cloudwatch_event_rule" "reporte" {
  name                = "${var.proyecto}-reporte-horario"
  description         = "Invoca la lambda reporte cada hora"
  schedule_expression = "rate(1 hour)"
}

resource "aws_cloudwatch_event_target" "reporte" {
  rule      = aws_cloudwatch_event_rule.reporte.name
  target_id = "lambda-reporte"
  arn       = var.lambda_reporte_arn
}

# permiso basado en recurso (no es un rol iam) para que eventbridge invoque la lambda
resource "aws_lambda_permission" "eventbridge" {
  statement_id  = "PermitirEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = var.lambda_reporte_nombre
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.reporte.arn
}
