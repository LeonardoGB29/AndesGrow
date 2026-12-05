# las lambdas de andesgrow con python 3.12. cada una tiene su rol iam
# ({proyecto}-lambda-{clave}) con la politica administrada
# AWSLambdaBasicExecutionRole para los logs y una politica inline de minimo
# privilegio derivada de las llamadas a aws de cloud/lambdas/.
#
#   http (api gateway):  ingest, estado, control
#   cola de telemetria:  persistencia, proyeccion, notificador (sqs)
#   programada:          reporte (eventbridge)

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
    archive = {
      source = "hashicorp/archive"
    }
  }
}

data "aws_caller_identity" "actual" {}

locals {
  # variables de entorno comunes; estan documentadas en cloud/.env.example
  entorno_comun = {
    TABLA_ESTADO  = var.tabla_estado
    TABLA_SERIES  = var.tabla_series
    BUCKET_DATOS  = var.bucket_datos
    TOPIC_ALERTAS = var.topic_alertas_arn
  }

  funciones = {
    ingest = {
      descripcion = "Recibe lotes del fog, los publica en SNS, recibe lecturas crudas (E2) y decide en la nube (E1)"
      timeout     = 15
      entorno = {
        TABLA_LOTES      = var.tabla_lotes
        API_KEY          = var.api_key
        CULTIVO          = var.cultivo
        ET0_MM_DIA       = tostring(var.et0_mm_dia)
        TOPIC_TELEMETRIA = var.topic_telemetria_arn
      }
    }
    estado = {
      descripcion = "Sirve estado, historial, alertas y version del modelo"
      timeout     = 15
      entorno     = {}
    }
    reporte = {
      descripcion = "Resume las ultimas 24 horas por kit y envia el resumen diario"
      timeout     = 60
      entorno = {
        HORA_RESUMEN_LOCAL = tostring(var.hora_resumen_local)
      }
    }
    persistencia = {
      descripcion = "Consumidor de la cola de telemetria: guarda el lote crudo en S3 y los puntos en series"
      timeout     = 30
      entorno     = {}
    }
    proyeccion = {
      descripcion = "Consumidor de la cola de telemetria: mantiene el ultimo estado de cada kit"
      timeout     = 30
      entorno     = {}
    }
    notificador = {
      descripcion = "Consumidor de la cola de telemetria: emite las alertas por SNS"
      timeout     = 30
      entorno     = {}
    }
    control = {
      descripcion = "Control plane: configuracion deseada y comandos para los fogs"
      # mayor que la espera maxima del long polling (10 s)
      timeout = 20
      entorno = {
        TABLA_FOGS    = var.tabla_fogs
        API_KEY       = var.api_key
        ADMIN_KEY     = var.admin_key
        TOPIC_CONTROL = var.topic_control_arn
        COLAS_CONTROL = jsonencode(var.colas_control_urls)
      }
    }
  }
}

# permisos de cada lambda, uno por llamada real a aws en cloud/lambdas/:
#   ingest (handler.py)
#     lotes:  PutItem condicional, UpdateItem (publicado), GetItem consistente (reintento)
#     series: PutItem (lecturas crudas del experimento E2)
#     sns:    Publish en el tema de telemetria
#   persistencia (handler.py)
#     s3:     PutObject en lotes/
#     series: PutItem y BatchWriteItem (batch_writer de puntos)
#   proyeccion (handler.py)
#     estado: UpdateItem (un kit) y PutItem (_ULTIMO_LOTE), ambos condicionales
#   notificador (handler.py y alertas.py)
#     estado: UpdateItem (marca y publicacion de la alerta)
#     series: PutItem (registro de la alerta)
#     sns:    Publish en el tema de alertas
#   estado (handler.py)
#     estado: Scan (GET /estado) y GetItem (GET /estado/{id_kit})
#     series: Query (historial y alertas)
#     s3:     GetObject y GetObjectVersion en modelos/ (head_object y la url
#             prefirmada de una version) y ListBucket, sin el cual head_object
#             responde 403 en vez del 404 que la lambda trata como "sin modelo"
#   reporte (handler.py)
#     estado: Scan (lista de kits), UpdateItem y DeleteItem (_ULTIMO_REPORTE)
#     series: Query (ultimas 24 horas por kit)
#     s3:     PutObject en reportes/
#     sns:    Publish del resumen diario
#   control (handler.py)
#     fogs:   GetItem, UpdateItem y Scan
#     sqs:    ReceiveMessage y DeleteMessage en las colas de control (lee en nombre del fog)
#     sns:    Publish en el tema de control
#   las tres lambdas de cola ademas necesitan los permisos que exige el event
#   source mapping de sqs sobre su propia cola.
locals {
  permisos_cola = {
    for clave, arn in var.colas_telemetria_arns : clave => {
      Sid      = "ColaDeTelemetria"
      Effect   = "Allow"
      Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
      Resource = [arn]
    }
  }

  permisos = {
    ingest = [
      {
        Sid      = "TablaLotes"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = [var.arns_tablas["lotes"]]
      },
      {
        Sid      = "LecturasCrudasEnSeries"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem"]
        Resource = [var.arns_tablas["series"]]
      },
      {
        Sid      = "PublicarTelemetria"
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = [var.topic_telemetria_arn]
      },
    ]
    persistencia = [
      local.permisos_cola["persistencia"],
      {
        Sid      = "LotesEnS3"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${var.bucket_datos_arn}/lotes/*"]
      },
      {
        Sid      = "TablaSeries"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:BatchWriteItem"]
        Resource = [var.arns_tablas["series"]]
      },
    ]
    proyeccion = [
      local.permisos_cola["proyeccion"],
      {
        Sid      = "TablaEstado"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:UpdateItem"]
        Resource = [var.arns_tablas["estado"]]
      },
    ]
    notificador = [
      local.permisos_cola["notificador"],
      {
        Sid      = "TablaEstado"
        Effect   = "Allow"
        Action   = ["dynamodb:UpdateItem"]
        Resource = [var.arns_tablas["estado"]]
      },
      {
        Sid      = "TablaSeries"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem"]
        Resource = [var.arns_tablas["series"]]
      },
      {
        Sid      = "Alertas"
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = [var.topic_alertas_arn]
      },
    ]
    estado = [
      {
        Sid      = "TablaEstado"
        Effect   = "Allow"
        Action   = ["dynamodb:Scan", "dynamodb:GetItem"]
        Resource = [var.arns_tablas["estado"]]
      },
      {
        Sid      = "TablaSeries"
        Effect   = "Allow"
        Action   = ["dynamodb:Query"]
        Resource = [var.arns_tablas["series"]]
      },
      {
        Sid      = "ModeloEnS3"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion"]
        Resource = ["${var.bucket_datos_arn}/modelos/*"]
      },
      {
        Sid      = "ListarBucketDatos"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = [var.bucket_datos_arn]
      },
    ]
    reporte = [
      {
        Sid      = "TablaEstado"
        Effect   = "Allow"
        Action   = ["dynamodb:Scan", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
        Resource = [var.arns_tablas["estado"]]
      },
      {
        Sid      = "TablaSeries"
        Effect   = "Allow"
        Action   = ["dynamodb:Query"]
        Resource = [var.arns_tablas["series"]]
      },
      {
        Sid      = "ReportesEnS3"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${var.bucket_datos_arn}/reportes/*"]
      },
      {
        Sid      = "ResumenDiario"
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = [var.topic_alertas_arn]
      },
    ]
    control = [
      {
        Sid      = "TablaFogs"
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Scan"]
        Resource = [var.arns_tablas["fogs"]]
      },
      {
        Sid      = "ColasDeControl"
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage"]
        Resource = values(var.colas_control_arns)
      },
      {
        Sid      = "PublicarComandos"
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = [var.topic_control_arn]
      },
    ]
  }
}

# solo el servicio lambda puede asumir los roles
data "aws_iam_policy_document" "confianza" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  for_each           = local.funciones
  name               = "${var.proyecto}-lambda-${each.key}"
  description        = "Rol de ejecucion de la lambda ${var.proyecto}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.confianza.json
}

# logs en cloudwatch (CreateLogStream y PutLogEvents)
resource "aws_iam_role_policy_attachment" "logs" {
  for_each   = local.funciones
  role       = aws_iam_role.lambda[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "minimo_privilegio" {
  for_each = local.funciones
  name     = "${var.proyecto}-lambda-${each.key}"
  role     = aws_iam_role.lambda[each.key].id

  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = local.permisos[each.key]
  })
}

# cada zip lleva los .py de su carpeta mas el modulo compartido comun.py
data "archive_file" "paquete" {
  for_each    = local.funciones
  type        = "zip"
  output_path = "${path.module}/build/${each.key}.zip"

  dynamic "source" {
    for_each = fileset("${var.ruta_lambdas}/${each.key}", "*.py")

    content {
      content  = file("${var.ruta_lambdas}/${each.key}/${source.value}")
      filename = source.value
    }
  }

  source {
    content  = file("${var.ruta_lambdas}/comun.py")
    filename = "comun.py"
  }
}

# el grupo de logs se crea antes que la lambda para poder fijar la retencion
resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.funciones
  name              = "/aws/lambda/${var.proyecto}-${each.key}"
  retention_in_days = var.retencion_logs_dias
}

resource "aws_lambda_function" "funcion" {
  for_each         = local.funciones
  function_name    = "${var.proyecto}-${each.key}"
  description      = each.value.descripcion
  role             = aws_iam_role.lambda[each.key].arn
  runtime          = "python3.12"
  handler          = "handler.lambda_handler"
  filename         = data.archive_file.paquete[each.key].output_path
  source_code_hash = data.archive_file.paquete[each.key].output_base64sha256
  timeout          = each.value.timeout
  memory_size      = 256

  environment {
    variables = merge(local.entorno_comun, each.value.entorno)
  }

  # los permisos deben existir antes de la primera invocacion
  depends_on = [
    aws_cloudwatch_log_group.lambda,
    aws_iam_role_policy_attachment.logs,
    aws_iam_role_policy.minimo_privilegio,
  ]
}

# las colas de telemetria entregan lotes de hasta 10 mensajes a su consumidor.
# ReportBatchItemFailures devuelve a la cola solo los mensajes que fallaron; tras
# maxReceiveCount intentos pasan a la dlq. maximum_concurrency protege a
# dynamodb de una ola de mensajes acumulados despues de una caida.
resource "aws_lambda_event_source_mapping" "telemetria" {
  for_each = var.colas_telemetria_arns

  event_source_arn                   = each.value
  function_name                      = aws_lambda_function.funcion[each.key].arn
  batch_size                         = 10
  maximum_batching_window_in_seconds = 5
  function_response_types            = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = 10
  }

  depends_on = [aws_iam_role_policy.minimo_privilegio]
}

# s3 avisa a la lambda control cuando se sube un modelo a modelos/; ella publica
# el comando "modelo" para todos los fogs. permiso basado en recurso, acotado al
# bucket y a esta cuenta
resource "aws_lambda_permission" "s3_modelo" {
  statement_id   = "PermitirS3"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.funcion["control"].function_name
  principal      = "s3.amazonaws.com"
  source_arn     = var.bucket_datos_arn
  source_account = data.aws_caller_identity.actual.account_id
}

resource "aws_s3_bucket_notification" "modelo_nuevo" {
  bucket = var.bucket_datos

  lambda_function {
    lambda_function_arn = aws_lambda_function.funcion["control"].arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "modelos/"
  }

  depends_on = [aws_lambda_permission.s3_modelo]
}
