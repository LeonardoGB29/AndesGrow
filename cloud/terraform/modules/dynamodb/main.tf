# tablas dynamodb on-demand de andesgrow (seccion 7 del contrato).

# lotes recibidos; la escritura condicional sobre lote_id da la idempotencia
resource "aws_dynamodb_table" "lotes" {
  name         = "${var.proyecto}-lotes"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "lote_id"

  attribute {
    name = "lote_id"
    type = "S"
  }
}

# ultimo estado por kit, marcas de alertas y los items internos _ULTIMO_LOTE y _ULTIMO_REPORTE
resource "aws_dynamodb_table" "estado_kits" {
  name         = "${var.proyecto}-estado-kits"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id_kit"

  attribute {
    name = "id_kit"
    type = "S"
  }
}

# un punto por lote y kit, mas alertas (pk ALERTAS) y lecturas crudas (pk CRUDO#kit); expira a los 30 dias
resource "aws_dynamodb_table" "series" {
  name         = "${var.proyecto}-series"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id_kit"
  range_key    = "ts"

  attribute {
    name = "id_kit"
    type = "S"
  }

  attribute {
    name = "ts"
    type = "S"
  }

  ttl {
    attribute_name = "ttl"
    enabled        = true
  }
}

# control plane: una fila por fog con su configuracion deseada (y la version),
# lo que el fog reporto como aplicado y su ultimo latido. no expira: es la
# fuente de verdad de la configuracion de cada nodo
resource "aws_dynamodb_table" "fogs" {
  name         = "${var.proyecto}-fogs"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "fog_id"

  attribute {
    name = "fog_id"
    type = "S"
  }
}
