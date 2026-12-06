# estado remoto de terraform en s3, con bloqueo nativo por archivo .tflock.
# el bucket andesgrow-tfstate-024882962295 no lo crea este proyecto: debe
# existir (versionado y privado) antes del primer terraform init.

terraform {
  backend "s3" {
    bucket       = "andesgrow-tfstate-024882962295"
    key          = "dev/terraform.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true
  }
}
