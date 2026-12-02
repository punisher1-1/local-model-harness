# Providers baked into the sandbox image (runs have no network). Add one here and
# rebuild to make it available to terraform_validate. Keep the AWS 5.x line in ../aws5.
terraform {
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    local   = { source = "hashicorp/local" }
    random  = { source = "hashicorp/random" }
    null    = { source = "hashicorp/null" }
    tls     = { source = "hashicorp/tls" }
    proxmox = { source = "bpg/proxmox" }
    docker  = { source = "kreuzwerker/docker" }
  }
}
