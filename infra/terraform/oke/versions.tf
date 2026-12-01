terraform {
  required_version = ">= 1.6.0, < 2.0.0"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "7.13.0"
    }
  }
}

provider "oci" {
  region = var.region
}
