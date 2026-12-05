# api gateway http api con las rutas del contrato (secciones 6 y 8) y una ruta $default
# para que una ruta desconocida reciba el 404 con el cuerpo del contrato.

locals {
  integraciones = {
    ingest  = var.lambda_ingest_arn
    estado  = var.lambda_estado_arn
    control = var.lambda_control_arn
  }

  nombres_lambdas = {
    ingest  = var.lambda_ingest_nombre
    estado  = var.lambda_estado_nombre
    control = var.lambda_control_nombre
  }

  # routeKey => lambda que la atiende; las lambdas enrutan por este mismo texto
  rutas = {
    "POST /lotes"             = "ingest"
    "POST /lecturas"          = "ingest"
    "POST /decidir"           = "ingest"
    "GET /estado"             = "estado"
    "GET /estado/{id_kit}"    = "estado"
    "GET /historial/{id_kit}" = "estado"
    "GET /alertas"            = "estado"
    "GET /modelo/version"     = "estado"

    # control plane: las rutas del fog usan x-api-key; las de administracion,
    # la clave de administrador (las verifica la lambda control)
    "GET /control/{fog_id}"        = "control"
    "POST /control/{fog_id}/ack"   = "control"
    "PUT /control/{fog_id}/config" = "control"
    "POST /control/comandos"       = "control"
    "GET /control/fogs"            = "control"

    # cualquier otra ruta: la lambda estado no la conoce y responde
    # 404 {"error":"ruta no encontrada"} en vez del {"message":"Not Found"} de api gateway
    "$default" = "estado"
  }
}

resource "aws_apigatewayv2_api" "http" {
  name          = "${var.proyecto}-api"
  description   = "API de AndesGrow para el fog y el frontend"
  protocol_type = "HTTP"

  # el frontend llama desde el sitio estatico de s3 o desde localhost
  cors_configuration {
    allow_origins = var.cors_origenes
    allow_methods = ["GET", "POST", "PUT", "OPTIONS"]
    allow_headers = ["content-type", "x-api-key"]
    max_age       = 3600
  }
}

resource "aws_apigatewayv2_integration" "lambda" {
  for_each               = local.integraciones
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = each.value
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "ruta" {
  for_each  = local.rutas
  api_id    = aws_apigatewayv2_api.http.id
  route_key = each.key
  target    = "integrations/${aws_apigatewayv2_integration.lambda[each.value].id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true
}

# permiso basado en recurso (no es un rol iam) para que api gateway invoque cada lambda
resource "aws_lambda_permission" "api" {
  for_each      = local.nombres_lambdas
  statement_id  = "PermitirApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = each.value
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}
