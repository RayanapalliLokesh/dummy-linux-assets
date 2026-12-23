module "vpc" {
  source      = "../../modules/vpc"
  name        = "shopkart-${var.env}"
  cidr        = var.cidr
  azs         = var.azs
  peer_vpc_id = "vpc-0a1b2c3d4e5f60002" # shared-services VPC
  peer_cidr   = "10.100.0.0/16"
}

resource "aws_security_group" "app" {
  name   = "shopkart-${var.env}-app"
  vpc_id = module.vpc.vpc_id
}

module "rds" {
  source     = "../../modules/rds"
  name       = "shopkart-${var.env}"
  subnet_ids = module.vpc.private_subnet_ids
  vpc_id     = module.vpc.vpc_id
  app_sg_id  = aws_security_group.app.id
}

module "invoices" {
  source = "../../modules/s3-bucket"
  name   = "shopkart-invoices-${var.env}-123456789012"
}

module "ecr" {
  source = "../../modules/ecr"
  repos  = ["order-service", "catalog-service", "payment-service", "cart-service", "frontend", "recommender"]
}

module "github_oidc" {
  source      = "../../modules/github-oidc"
  repo        = "shopkart/shopkart-platform"
  policy_arns = ["arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPowerUser"]
}

resource "aws_sqs_queue" "notification_dlq" { name = "notification-dlq" }
resource "aws_sqs_queue" "notification" {
  name                       = "notification-queue"
  visibility_timeout_seconds = 30
  redrive_policy             = jsonencode({ deadLetterTargetArn = aws_sqs_queue.notification_dlq.arn, maxReceiveCount = 3 })
}
resource "aws_sns_topic" "order_events" { name = "order-events" }
resource "aws_sns_topic_subscription" "notification" {
  topic_arn = aws_sns_topic.order_events.arn
  protocol  = "sqs"
  endpoint  = aws_sqs_queue.notification.arn
}

resource "aws_dynamodb_table" "sessions" {
  name         = "sessions"
  billing_mode = "PAY_PER_REQUEST" # fix for the 2026-12-14 throttling incident
  hash_key     = "sessionId"
  attribute {
    name = "sessionId"
    type = "S"
  }
  ttl {
    attribute_name = "expiresAt"
    enabled        = true
  }
  point_in_time_recovery { enabled = true }
}
