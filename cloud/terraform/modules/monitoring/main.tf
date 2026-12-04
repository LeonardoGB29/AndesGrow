# observabilidad: dashboard de cloudwatch, alarma de errores de ingest y alarmas de
# las colas de mensajes fallidos (dlq) del desacoplamiento con sqs.
# los grupos de logs con retencion viven en el modulo lambdas porque deben
# existir antes que cada funcion.

locals {
  funciones = values(var.nombres_lambdas)

  # ingest, estado y control atrapan sus excepciones y responden 500, y los
  # consumidores de sqs devuelven batchItemFailures sin lanzar: en ambos casos
  # lambda cuenta la invocacion como exitosa y la metrica Errors no sube. el
  # fallo se cuenta desde el log: comun.atender y comun.procesar_registros_sqs
  # escriben esta frase (comun.MARCA_FALLO).
  patron_fallo      = "\"fallo inesperado\""
  espacio_metricas  = "${var.proyecto}/Lambdas"
  lambdas_con_fallo = ["ingest", "estado", "control", "persistencia", "proyeccion", "notificador"]
  metricas_de_fallo = { for clave in local.lambdas_con_fallo : clave => "fallos_internos_${clave}" }

  # metricas de lambda del dashboard: una grafica por metrica, una linea por funcion
  metricas_lambda = [
    { titulo = "invocaciones", metrica = "Invocations", estadistica = "Sum" },
    { titulo = "errores y fallos internos (respuestas 500)", metrica = "Errors", estadistica = "Sum" },
    { titulo = "duración p50 (ms)", metrica = "Duration", estadistica = "p50" },
    { titulo = "duración p95 (ms)", metrica = "Duration", estadistica = "p95" },
    { titulo = "concurrencia máxima", metrica = "ConcurrentExecutions", estadistica = "Maximum" },
    { titulo = "throttles", metrica = "Throttles", estadistica = "Sum" },
  ]

  graficas_lambda = [
    for indice, grafica in local.metricas_lambda : {
      type   = "metric"
      x      = (indice % 2) * 12
      y      = floor(indice / 2) * 6
      width  = 12
      height = 6
      properties = {
        title   = "Lambda: ${grafica.titulo}"
        region  = var.region
        view    = "timeSeries"
        stacked = false
        period  = 60
        stat    = grafica.estadistica
        metrics = concat(
          [for funcion in local.funciones : ["AWS/Lambda", grafica.metrica, "FunctionName", funcion]],
          [for metrica in values(local.metricas_de_fallo) : [local.espacio_metricas, metrica] if grafica.metrica == "Errors"],
        )
      }
    }
  ]

  # colas de trabajo: mensajes acumulados y antiguedad del mas viejo. un consumidor
  # caido se nota aqui antes de que los mensajes lleguen a la dlq
  graficas_colas = [
    {
      type   = "metric"
      x      = 0
      y      = 24
      width  = 12
      height = 6
      properties = {
        title   = "SQS: mensajes visibles por cola"
        region  = var.region
        view    = "timeSeries"
        stacked = false
        period  = 60
        stat    = "Maximum"
        metrics = [for nombre in values(var.nombres_colas) : ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", nombre]]
      }
    },
    {
      type   = "metric"
      x      = 12
      y      = 24
      width  = 12
      height = 6
      properties = {
        title   = "SQS: antigüedad del mensaje más viejo (s)"
        region  = var.region
        view    = "timeSeries"
        stacked = false
        period  = 60
        stat    = "Maximum"
        metrics = [for nombre in values(var.nombres_colas) : ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", nombre]]
      }
    },
    {
      type   = "metric"
      x      = 0
      y      = 30
      width  = 24
      height = 6
      properties = {
        title   = "SQS: mensajes en colas de fallidos (dlq)"
        region  = var.region
        view    = "timeSeries"
        stacked = false
        period  = 300
        stat    = "Maximum"
        metrics = [for nombre in values(var.nombres_colas_fallidas) : ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", nombre]]
      }
    },
  ]

  graficas_api = [
    {
      type   = "metric"
      x      = 0
      y      = 18
      width  = 12
      height = 6
      properties = {
        title   = "API Gateway: latencia (ms)"
        region  = var.region
        view    = "timeSeries"
        stacked = false
        period  = 60
        stat    = "p95"
        metrics = [
          ["AWS/ApiGateway", "Latency", "ApiId", var.api_id, { stat = "p50", label = "latencia p50" }],
          ["AWS/ApiGateway", "Latency", "ApiId", var.api_id, { stat = "p95", label = "latencia p95" }],
          ["AWS/ApiGateway", "IntegrationLatency", "ApiId", var.api_id, { stat = "p95", label = "integración p95" }],
        ]
      }
    },
    {
      type   = "metric"
      x      = 12
      y      = 18
      width  = 12
      height = 6
      properties = {
        title   = "API Gateway: solicitudes, 4xx y 5xx"
        region  = var.region
        view    = "timeSeries"
        stacked = false
        period  = 60
        stat    = "Sum"
        metrics = [
          ["AWS/ApiGateway", "Count", "ApiId", var.api_id, { label = "solicitudes" }],
          ["AWS/ApiGateway", "4xx", "ApiId", var.api_id, { label = "4xx" }],
          ["AWS/ApiGateway", "5xx", "ApiId", var.api_id, { label = "5xx" }],
        ]
      }
    },
  ]
}

resource "aws_cloudwatch_dashboard" "principal" {
  dashboard_name = "${var.proyecto}-dashboard"
  dashboard_body = jsonencode({ widgets = concat(local.graficas_lambda, local.graficas_api, local.graficas_colas) })
}

# cuenta en una metrica propia cada fallo inesperado que termina en respuesta 500
resource "aws_cloudwatch_log_metric_filter" "fallos_internos" {
  for_each       = local.metricas_de_fallo
  name           = "${var.proyecto}-fallos-internos-${each.key}"
  log_group_name = var.grupos_logs[each.key]
  pattern        = local.patron_fallo

  metric_transformation {
    namespace     = local.espacio_metricas
    name          = each.value
    value         = "1"
    default_value = "0"
    unit          = "Count"
  }
}

# avisa por el mismo tema de alertas si la lambda ingest falla: suma los errores
# que ve lambda (timeout, memoria, importacion) y los fallos internos del log
resource "aws_cloudwatch_metric_alarm" "errores_ingest" {
  alarm_name          = "${var.proyecto}-errores-ingest"
  alarm_description   = "La lambda ingest falló o respondió 500 en los últimos 5 minutos"
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.topic_alertas_arn]

  metric_query {
    id = "errores_lambda"

    metric {
      namespace   = "AWS/Lambda"
      metric_name = "Errors"
      stat        = "Sum"
      period      = 300

      dimensions = {
        FunctionName = var.nombres_lambdas["ingest"]
      }
    }
  }

  metric_query {
    id = "fallos_internos"

    metric {
      namespace   = aws_cloudwatch_log_metric_filter.fallos_internos["ingest"].metric_transformation[0].namespace
      metric_name = aws_cloudwatch_log_metric_filter.fallos_internos["ingest"].metric_transformation[0].name
      stat        = "Sum"
      period      = 300
    }
  }

  metric_query {
    id          = "total"
    expression  = "FILL(errores_lambda, 0) + FILL(fallos_internos, 0)"
    label       = "errores de ingest"
    return_data = true
  }
}

# cualquier mensaje en una dlq es un mensaje que fallo todos sus intentos: avisa
# por el tema de alertas. sqs publica sus metricas cada 5 minutos
resource "aws_cloudwatch_metric_alarm" "mensajes_fallidos" {
  for_each            = var.nombres_colas_fallidas
  alarm_name          = "${var.proyecto}-dlq-${each.key}"
  alarm_description   = "Hay mensajes en la cola de fallidos ${each.value}: revisar los logs del consumidor y reprocesarlos con redrive"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.topic_alertas_arn]

  dimensions = {
    QueueName = each.value
  }
}
