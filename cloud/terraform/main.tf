# infraestructura serverless de andesgrow en la cuenta propia de aws
# (var.cuenta_aws, region var.region).
# cada lambda tiene su propio rol iam de minimo privilegio (modulo lambdas).
# el estado vive en s3 (backend.tf) y las claves del fog y de administracion se
# leen de ssm, asi que no hay secretos en terraform.tfvars.
# data plane: api -> ingest -> sns telemetria -> colas sqs -> consumidores.
# control plane: api -> control <-> sns control -> cola sqs por fog (modulo mensajeria).

terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.60"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  region = var.region

  # evita aplicar por error con credenciales de otra cuenta
  allowed_account_ids = [var.cuenta_aws]

  default_tags {
    tags = {
      Proyecto = var.proyecto
    }
  }
}

# clave compartida con el fog; se crea una vez fuera de terraform como
# SecureString en /andesgrow/api_key (ver cloud/README.md)
data "aws_ssm_parameter" "api_key" {
  name            = "/andesgrow/api_key"
  with_decryption = true
}

# clave de las rutas de administracion del control plane (distinta de la del fog);
# se crea una vez fuera de terraform como SecureString en /andesgrow/admin_key
data "aws_ssm_parameter" "admin_key" {
  name            = "/andesgrow/admin_key"
  with_decryption = true
}

module "dynamodb" {
  source   = "./modules/dynamodb"
  proyecto = var.proyecto
}

module "s3" {
  source           = "./modules/s3"
  proyecto         = var.proyecto
  frontend_publico = var.frontend_publico
}

module "sns" {
  source        = "./modules/sns"
  proyecto      = var.proyecto
  email_alertas = var.email_alertas
}

module "mensajeria" {
  source   = "./modules/mensajeria"
  proyecto = var.proyecto
  fog_ids  = var.fog_ids
}

module "lambdas" {
  source              = "./modules/lambdas"
  proyecto            = var.proyecto
  ruta_lambdas        = "${path.root}/../lambdas"
  retencion_logs_dias = var.retencion_logs_dias
  api_key             = data.aws_ssm_parameter.api_key.value
  admin_key           = data.aws_ssm_parameter.admin_key.value
  tabla_lotes         = module.dynamodb.tabla_lotes
  tabla_estado        = module.dynamodb.tabla_estado
  tabla_series        = module.dynamodb.tabla_series
  tabla_fogs          = module.dynamodb.tabla_fogs
  arns_tablas         = module.dynamodb.arns
  bucket_datos        = module.s3.bucket_datos
  bucket_datos_arn    = module.s3.bucket_datos_arn
  topic_alertas_arn   = module.sns.topic_arn

  topic_telemetria_arn  = module.mensajeria.topic_telemetria_arn
  topic_control_arn     = module.mensajeria.topic_control_arn
  colas_telemetria_arns = module.mensajeria.colas_telemetria_arns
  colas_control_arns    = module.mensajeria.colas_control_arns
  colas_control_urls    = module.mensajeria.colas_control_urls

  cultivo            = var.cultivo
  et0_mm_dia         = var.et0_mm_dia
  hora_resumen_local = var.hora_resumen_local
}

module "api" {
  source               = "./modules/api"
  proyecto             = var.proyecto
  cors_origenes        = var.cors_origenes
  lambda_ingest_arn    = module.lambdas.arns["ingest"]
  lambda_ingest_nombre = module.lambdas.nombres["ingest"]
  lambda_estado_arn    = module.lambdas.arns["estado"]
  lambda_estado_nombre = module.lambdas.nombres["estado"]

  lambda_control_arn    = module.lambdas.arns["control"]
  lambda_control_nombre = module.lambdas.nombres["control"]
}

module "eventbridge" {
  source                = "./modules/eventbridge"
  proyecto              = var.proyecto
  lambda_reporte_arn    = module.lambdas.arns["reporte"]
  lambda_reporte_nombre = module.lambdas.nombres["reporte"]
}

module "monitoring" {
  source            = "./modules/monitoring"
  proyecto          = var.proyecto
  region            = var.region
  nombres_lambdas   = module.lambdas.nombres
  grupos_logs       = module.lambdas.grupos_logs
  api_id            = module.api.api_id
  topic_alertas_arn = module.sns.topic_arn

  nombres_colas          = module.mensajeria.nombres_colas
  nombres_colas_fallidas = module.mensajeria.nombres_colas_fallidas
}
