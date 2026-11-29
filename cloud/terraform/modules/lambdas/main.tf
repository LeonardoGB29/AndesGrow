# las tres lambdas de andesgrow (ingest, estado, reporte) con python 3.12.
# cada una tiene su rol iam ({proyecto}-lambda-{clave}) con la politica
# administrada AWSLambdaBasicExecutionRole para los logs y una politica inline
# de minimo privilegio derivada de las llamadas a aws de cloud/lambdas/.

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
      descripcion = "Recibe lotes del fog, lecturas crudas (E2) y decide en la nube (E1)"
      timeout     = 15
      entorno = {
        TABLA_LOTES = var.tabla_lotes
        API_KEY     = var.api_key
        CULTIVO     = var.cultivo
        ET0_MM_DIA  = tostring(var.et0_mm_dia)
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
  }
}

# permisos de cada lambda, uno por llamada real a aws en cloud/lambdas/:
#   ingest (handler.py y alertas.py)
#     lotes:  PutItem condicional y UpdateItem (procesado), GetItem consistente (reintento)
#     series: PutItem (lecturas crudas y alertas) y BatchWriteItem (batch_writer de puntos)
#     estado: PutItem y UpdateItem (estado del kit, _ULTIMO_LOTE, marcas de alerta)
#     s3:     PutObject en lotes/
#     sns:    Publish de alertas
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
locals {
  permisos = {
    ingest = [
      {
        Sid      = "TablaLotes"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:UpdateItem"]
        Resource = [var.arns_tablas["lotes"]]
      },
      {
        Sid      = "TablaSeries"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:BatchWriteItem"]
        Resource = [var.arns_tablas["series"]]
      },
      {
        Sid      = "TablaEstado"
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:UpdateItem"]
        Resource = [var.arns_tablas["estado"]]
      },
      {
        Sid      = "LotesEnS3"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${var.bucket_datos_arn}/lotes/*"]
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
