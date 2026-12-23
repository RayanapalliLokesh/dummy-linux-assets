terraform {
  required_version = ">= 1.10"
  backend "s3" {
    bucket       = "shopkart-tfstate-123456789012"
    key          = "prod/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true # S3-native state locking (no DynamoDB table needed)
  }
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.80" }
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { project = "shopkart", env = var.env, managed-by = "terraform" } }
}
