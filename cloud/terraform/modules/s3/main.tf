# buckets de andesgrow: datos (privado y versionado) y frontend.
# con var.frontend_publico = true el frontend es un sitio estatico de lectura
# anonima; con false queda privado y sin politica publica (el frontend corre en
# local), para cuentas que bloquean el acceso publico de s3.

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
    random = {
      source = "hashicorp/random"
    }
  }
}

# sufijo aleatorio porque los nombres de bucket son unicos en todo aws
resource "random_id" "sufijo" {
  byte_length = 4
}

# bucket de datos: lotes/, reportes/ y modelos/
resource "aws_s3_bucket" "datos" {
  bucket = "${var.proyecto}-datos-${random_id.sufijo.hex}"

  # permite terraform destroy del entorno dev aunque queden objetos y versiones
  force_destroy = true
}

# el versionado da el VersionId que identifica cada modelo publicado
resource "aws_s3_bucket_versioning" "datos" {
  bucket = aws_s3_bucket.datos.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "datos" {
  bucket                  = aws_s3_bucket.datos.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# bucket del frontend: sitio estatico de la spa cuando frontend_publico = true
resource "aws_s3_bucket" "frontend" {
  bucket        = "${var.proyecto}-frontend-${random_id.sufijo.hex}"
  force_destroy = true
}

# solo con frontend_publico = true. el documento de error tambien es
# index.html para que las rutas de la spa resuelvan en el cliente
resource "aws_s3_bucket_website_configuration" "frontend" {
  count  = var.frontend_publico ? 1 : 0
  bucket = aws_s3_bucket.frontend.id

  index_document {
    suffix = "index.html"
  }

  error_document {
    key = "index.html"
  }
}

# se siguen bloqueando las acl publicas; si el frontend es publico solo se
# permite la politica de lectura de abajo, si no se bloquea todo
resource "aws_s3_bucket_public_access_block" "frontend" {
  bucket                  = aws_s3_bucket.frontend.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = !var.frontend_publico
  restrict_public_buckets = !var.frontend_publico
}

# politica de bucket (no es un recurso iam): lectura anonima de los archivos del sitio
# solo existe con frontend_publico = true
resource "aws_s3_bucket_policy" "frontend" {
  count  = var.frontend_publico ? 1 : 0
  bucket = aws_s3_bucket.frontend.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "LecturaPublicaDelSitio"
      Effect    = "Allow"
      Principal = "*"
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.frontend.arn}/*"
    }]
  })

  # la politica publica se rechaza si el bloqueo de acceso publico aun no se ajusto
  depends_on = [aws_s3_bucket_public_access_block.frontend]
}
