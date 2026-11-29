# infraestructura serverless de andesgrow en aws academy learner lab.
# todas las lambdas usan el rol existente LabRole (var.lab_role_arn): aqui no
# se crea ningun rol ni politica iam. el estado de terraform es local.

terraform {
  required_version = ">= 1.5.0"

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

  default_tags {
    tags = {
      Proyecto = var.proyecto
    }
  }
}

module "dynamodb" {
  source   = "./modules/dynamodb"
  proyecto = var.proyecto
}

module "s3" {
  source   = "./modules/s3"
  proyecto = var.proyecto
}

module "sns" {
  source        = "./modules/sns"
  proyecto      = var.proyecto
  email_alertas = var.email_alertas
}

module "lambdas" {
  source              = "./modules/lambdas"
  proyecto            = var.proyecto
  lab_role_arn        = var.lab_role_arn
  ruta_lambdas        = "${path.root}/../lambdas"
  retencion_logs_dias = var.retencion_logs_dias
  api_key             = var.api_key
  tabla_lotes         = module.dynamodb.tabla_lotes
  tabla_estado        = module.dynamodb.tabla_estado
  tabla_series        = module.dynamodb.tabla_series
  bucket_datos        = module.s3.bucket_datos
  topic_alertas_arn   = module.sns.topic_arn
  cultivo             = var.cultivo
  et0_mm_dia          = var.et0_mm_dia
  hora_resumen_local  = var.hora_resumen_local
}

module "api" {
  source               = "./modules/api"
  proyecto             = var.proyecto
  cors_origenes        = var.cors_origenes
  lambda_ingest_arn    = module.lambdas.arns["ingest"]
  lambda_ingest_nombre = module.lambdas.nombres["ingest"]
  lambda_estado_arn    = module.lambdas.arns["estado"]
  lambda_estado_nombre = module.lambdas.nombres["estado"]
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
}
