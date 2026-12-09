terraform {
  required_version = ">= 1.10"

  cloud {
    organization = "destiny-evidence"

    workspaces {
      project = "DESTINY"
      tags    = ["taxonomy-builder"]
    }
  }

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.26"
    }

    azuread = {
      source  = "hashicorp/azuread"
      version = "~> 3.1"
    }

    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.9"
    }

    random = {
      source  = "hashicorp/random"
      version = "~> 3.7"
    }

    github = {
      source  = "integrations/github"
      version = "~> 6.6"
    }

    dnsimple = {
      source  = "dnsimple/dnsimple"
      version = "2.0.1"
    }
}
}

provider "azurerm" {
  features {}
}

provider "azuread" {
}

provider "azapi" {
}

provider "github" {
  owner = "destiny-evidence"
  app_auth {
    id              = var.github_app_id
    installation_id = var.github_app_installation_id
    pem_file        = var.github_app_pem
  }
}

provider "dnsimple" {
  token   = var.dnsimple_token
  account = var.dnsimple_account_id
}
