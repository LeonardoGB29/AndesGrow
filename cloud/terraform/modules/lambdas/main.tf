# las tres lambdas de andesgrow (ingest, estado, reporte) con python 3.12.
# todas usan el rol LabRole recibido en var.lab_role_arn; no se crea iam.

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
  role             = var.lab_role_arn
  runtime          = "python3.12"
  handler          = "handler.lambda_handler"
  filename         = data.archive_file.paquete[each.key].output_path
  source_code_hash = data.archive_file.paquete[each.key].output_base64sha256
  timeout          = each.value.timeout
  memory_size      = 256

  environment {
    variables = merge(local.entorno_comun, each.value.entorno)
  }

  depends_on = [aws_cloudwatch_log_group.lambda]
}
