# acceso de github actions a aws sin claves de larga duracion (oidc).
# github emite un token por cada ejecucion; aws lo cambia por credenciales
# temporales de uno de estos dos roles:
#   andesgrow-ci-plan    pull requests: solo lectura + bloqueo del estado (terraform plan)
#   andesgrow-ci-deploy  entorno "produccion" de github: despliega (terraform apply y s3 sync)
# el primer apply de este archivo se hace desde una laptop; despues lo usa el pipeline.

variable "github_repo" {
  description = "Repositorio de GitHub (owner/repo) autorizado a asumir los roles de CI/CD."
  type        = string
  default     = "LeonardoGB29/AndesGrow"
}

variable "bucket_estado_tf" {
  description = "Bucket S3 del estado de Terraform (el mismo de backend.tf)."
  type        = string
}

# proveedor de identidad oidc de github (uno por cuenta)
resource "aws_iam_openid_connect_provider" "github" {
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]
}

# confianza: solo tokens de este repositorio y del "sujeto" indicado
data "aws_iam_policy_document" "confianza_github" {
  for_each = {
    plan   = "repo:${var.github_repo}:pull_request"
    deploy = "repo:${var.github_repo}:environment:produccion"
  }

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = [each.value]
    }
  }
}

# rol de los pull requests: lee todo, solo escribe el archivo de bloqueo del estado
resource "aws_iam_role" "ci_plan" {
  name                 = "andesgrow-ci-plan"
  assume_role_policy   = data.aws_iam_policy_document.confianza_github["plan"].json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "ci_plan_lectura" {
  role       = aws_iam_role.ci_plan.name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

data "aws_iam_policy_document" "ci_plan_extra" {
  # terraform plan crea y borra el .tflock en el bucket del estado
  statement {
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["arn:aws:s3:::${var.bucket_estado_tf}/*.tflock"]
  }
  # leer los parametros securestring de ssm (api_key y admin_key)
  statement {
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "ci_plan_extra" {
  name   = "andesgrow-ci-plan-extra"
  role   = aws_iam_role.ci_plan.id
  policy = data.aws_iam_policy_document.ci_plan_extra.json
}

# rol de despliegue: solo lo asume un job con environment "produccion",
# que en github exige la aprobacion de un revisor antes de correr
resource "aws_iam_role" "ci_deploy" {
  name                 = "andesgrow-ci-deploy"
  assume_role_policy   = data.aws_iam_policy_document.confianza_github["deploy"].json
  max_session_duration = 3600
}

# terraform crea roles iam, colas, lambdas, etc.; por eso necesita permisos amplios.
# el riesgo se acota con la confianza (solo el environment produccion) y la aprobacion manual.
resource "aws_iam_role_policy_attachment" "ci_deploy_admin" {
  role       = aws_iam_role.ci_deploy.name
  policy_arn = "arn:aws:iam::aws:policy/AdministratorAccess"
}

output "rol_ci_plan_arn" {
  description = "ARN para el secreto AWS_ROLE_PLAN de GitHub."
  value       = aws_iam_role.ci_plan.arn
}

output "rol_ci_deploy_arn" {
  description = "ARN para el secreto AWS_ROLE_DEPLOY de GitHub."
  value       = aws_iam_role.ci_deploy.arn
}
