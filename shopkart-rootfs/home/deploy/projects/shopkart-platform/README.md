# shopkart-platform

Monorepo for the ShopKart e-commerce platform.

| Path | What |
|---|---|
| `apps/order-service` | Spring Boot 3 / Java 21 (Maven **and** Gradle builds, IntelliJ + Eclipse run configs) |
| `apps/catalog-service` | Node.js 22 / Express |
| `apps/payment-service` | Go 1.23 (distroless, multi-arch) |
| `apps/recommender` | Python 3.12 / Flask + gunicorn |
| `apps/frontend` | React 18 + Vite, served by nginx |
| `docker/` | Compose stack, Buildx bake file, networking lab, broken examples |
| `k8s/` | Kustomize base/overlays, eksctl, Karpenter, add-ons, broken manifests |
| `helm/shopkart-service` | Generic chart used by every service (Argo CD ApplicationSet) |
| `terraform/` | VPC (NAT, peering), RDS, S3, ECR, GitHub OIDC, SQS/SNS, DynamoDB |
| `ansible/` | Roles for VM fleet, inventory (static + aws_ec2), vault |
| `aws/` | CloudFormation, IAM, S3, EventBridge, Route 53, ACM, CodeBuild/Pipeline, Beanstalk, Amplify, Identity Center |
| `Jenkinsfile`, `jenkins/` | Declarative pipeline + Groovy shared library |
| `.github/` | GitHub Actions (CI matrix, OIDC deploy), CODEOWNERS, templates |
| `argocd/` | AppProject, Application, ApplicationSet |
| `observability/` | Prometheus rules (+ promtool tests), Grafana, ADOT, CloudWatch, replay lab |

Chaos knobs (env vars) for failure practice: `CHAOS_FAIL_RATE` (order), `CHAOS_ERROR_RATE` (catalog),
`CHAOS_DECLINE_RATE` / `CHAOS_SLOW_MS` (payment), `CHAOS_LATENCY_MS` (recommender).
