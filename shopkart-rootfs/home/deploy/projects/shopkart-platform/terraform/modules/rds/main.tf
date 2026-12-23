variable "name" { type = string }
# engine: "postgres" or "mysql"
variable "engine" {
  type    = string
  default = "postgres"
}
variable "engine_ver" {
  type    = string
  default = "16.4"
}
variable "instance" {
  type    = string
  default = "db.t4g.medium"
}
variable "subnet_ids" { type = list(string) }
variable "vpc_id" { type = string }
variable "app_sg_id" { type = string }

resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

resource "aws_security_group" "db" {
  name   = "${var.name}-db"
  vpc_id = var.vpc_id
  ingress {
    from_port       = var.engine == "postgres" ? 5432 : 3306
    to_port         = var.engine == "postgres" ? 5432 : 3306
    protocol        = "tcp"
    security_groups = [var.app_sg_id]
  }
}

resource "aws_db_parameter_group" "this" {
  name   = "${var.name}-params"
  family = var.engine == "postgres" ? "postgres16" : "mysql8.0"
  dynamic "parameter" {
    for_each = var.engine == "postgres" ? { log_min_duration_statement = "1000", max_connections = "400" } : { slow_query_log = "1", long_query_time = "1" }
    content {
      name         = parameter.key
      value        = parameter.value
      apply_method = "pending-reboot"
    }
  }
}

resource "aws_db_instance" "this" {
  identifier                      = var.name
  engine                          = var.engine
  engine_version                  = var.engine_ver
  instance_class                  = var.instance
  allocated_storage               = 50
  max_allocated_storage           = 500
  storage_type                    = "gp3"
  storage_encrypted               = true
  db_name                         = "shopkart"
  username                        = "shopkart_admin"
  manage_master_user_password     = true # password lives in Secrets Manager, never in state
  multi_az                        = true
  db_subnet_group_name            = aws_db_subnet_group.this.name
  vpc_security_group_ids          = [aws_security_group.db.id]
  parameter_group_name            = aws_db_parameter_group.this.name
  backup_retention_period         = 14
  deletion_protection             = true
  performance_insights_enabled    = true
  enabled_cloudwatch_logs_exports = var.engine == "postgres" ? ["postgresql"] : ["slowquery", "error"]
  skip_final_snapshot             = false
  final_snapshot_identifier       = "${var.name}-final"
}

output "endpoint" { value = aws_db_instance.this.address }
output "master_secret_arn" { value = aws_db_instance.this.master_user_secret[0].secret_arn }
