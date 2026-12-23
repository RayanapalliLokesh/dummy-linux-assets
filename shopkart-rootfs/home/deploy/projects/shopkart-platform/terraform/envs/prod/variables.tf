variable "region" {
  type    = string
  default = "us-east-1"
}
variable "env" { type = string }
variable "cidr" { type = string }
variable "azs" { type = list(string) }
