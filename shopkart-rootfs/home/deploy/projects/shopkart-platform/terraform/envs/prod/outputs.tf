output "vpc_id" { value = module.vpc.vpc_id }
output "rds_endpoint" { value = module.rds.endpoint }
output "ecr_urls" { value = module.ecr.urls }
output "gha_role_arn" { value = module.github_oidc.role_arn }
