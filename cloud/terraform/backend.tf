# estado remoto de terraform en s3, con bloqueo nativo por archivo .tflock.
# el bucket andesgrow-tfstate-205930638888 no lo crea este proyecto: debe
# existir (versionado y privado) antes del primer terraform init.

terraform {
  backend "s3" {
    bucket       = "andesgrow-tfstate-205930638888"
    key          = "dev/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}
