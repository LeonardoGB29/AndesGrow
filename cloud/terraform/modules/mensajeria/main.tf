# desacoplamiento con sns y sqs.
#
# data plane (fog -> nube): la lambda ingest publica cada lote aceptado en el tema
# de telemetria; de el cuelgan tres colas, una por consumidor (persistencia,
# proyeccion y notificador), cada una con su cola de mensajes fallidos (dlq).
# un consumidor caido acumula mensajes en su cola sin afectar a los otros.
#
# control plane (nube -> fog): la lambda control publica comandos en el tema de
# control con los atributos fog_id y tipo; cada fog tiene su cola, suscrita con
# un filtro que deja pasar los comandos para su fog_id o para "*" (todos).
#
# las colas usan cifrado sqs-sse, long polling y solo aceptan trafico tls. cada
# cola acepta mensajes unicamente del tema al que esta suscrita (aws:SourceArn).

locals {
  consumidores = toset(["persistencia", "proyeccion", "notificador"])
  catorce_dias = 14 * 24 * 3600
  cuatro_dias  = 4 * 24 * 3600
}

# ------------------------------------------------------------------ telemetria

resource "aws_sns_topic" "telemetria" {
  name = "${var.proyecto}-telemetria"
}

resource "aws_sqs_queue" "telemetria_dlq" {
  for_each                  = local.consumidores
  name                      = "${var.proyecto}-telemetria-${each.key}-dlq"
  message_retention_seconds = local.catorce_dias
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "telemetria" {
  for_each = local.consumidores
  name     = "${var.proyecto}-telemetria-${each.key}"

  # 6 veces el timeout de la lambda consumidora (30 s), como pide lambda para sqs
  visibility_timeout_seconds = 180
  message_retention_seconds  = local.cuatro_dias
  receive_wait_time_seconds  = 20
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.telemetria_dlq[each.key].arn
    maxReceiveCount     = var.intentos_maximos
  })
}

data "aws_iam_policy_document" "telemetria" {
  for_each = local.consumidores

  statement {
    sid       = "SoloElTemaDeTelemetria"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.telemetria[each.key].arn]

    principals {
      type        = "Service"
      identifiers = ["sns.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_sns_topic.telemetria.arn]
    }
  }

  statement {
    sid       = "SoloTls"
    effect    = "Deny"
    actions   = ["sqs:*"]
    resources = [aws_sqs_queue.telemetria[each.key].arn]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_sqs_queue_policy" "telemetria" {
  for_each  = local.consumidores
  queue_url = aws_sqs_queue.telemetria[each.key].id
  policy    = data.aws_iam_policy_document.telemetria[each.key].json
}

# raw_message_delivery: el cuerpo del mensaje es el json que publico ingest, sin el sobre de sns
resource "aws_sns_topic_subscription" "telemetria" {
  for_each             = local.consumidores
  topic_arn            = aws_sns_topic.telemetria.arn
  protocol             = "sqs"
  endpoint             = aws_sqs_queue.telemetria[each.key].arn
  raw_message_delivery = true

  depends_on = [aws_sqs_queue_policy.telemetria]
}

# --------------------------------------------------------------------- control

resource "aws_sns_topic" "control" {
  name = "${var.proyecto}-control"
}

resource "aws_sqs_queue" "control_dlq" {
  for_each                  = toset(var.fog_ids)
  name                      = "${var.proyecto}-control-${each.key}-dlq"
  message_retention_seconds = local.catorce_dias
  sqs_managed_sse_enabled   = true
}

# la lambda control lee esta cola en nombre del fog y oculta los comandos 60 s;
# si el fog nunca los confirma terminan en la dlq. la retencion maxima deja que
# un fog apagado una semana siga recibiendo los comandos pendientes al volver
resource "aws_sqs_queue" "control" {
  for_each = toset(var.fog_ids)
  name     = "${var.proyecto}-control-${each.key}"

  visibility_timeout_seconds = 60
  message_retention_seconds  = local.catorce_dias
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.control_dlq[each.key].arn
    maxReceiveCount     = 10
  })
}

data "aws_iam_policy_document" "control" {
  for_each = toset(var.fog_ids)

  statement {
    sid       = "SoloElTemaDeControl"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.control[each.key].arn]

    principals {
      type        = "Service"
      identifiers = ["sns.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_sns_topic.control.arn]
    }
  }

  statement {
    sid       = "SoloTls"
    effect    = "Deny"
    actions   = ["sqs:*"]
    resources = [aws_sqs_queue.control[each.key].arn]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_sqs_queue_policy" "control" {
  for_each  = toset(var.fog_ids)
  queue_url = aws_sqs_queue.control[each.key].id
  policy    = data.aws_iam_policy_document.control[each.key].json
}

# cada fog recibe los comandos con su fog_id y los dirigidos a "*"
resource "aws_sns_topic_subscription" "control" {
  for_each             = toset(var.fog_ids)
  topic_arn            = aws_sns_topic.control.arn
  protocol             = "sqs"
  endpoint             = aws_sqs_queue.control[each.key].arn
  raw_message_delivery = true

  filter_policy_scope = "MessageAttributes"
  filter_policy       = jsonencode({ fog_id = [each.key, "*"] })

  depends_on = [aws_sqs_queue_policy.control]
}
