# ShopKart DevOps Practice Set

A complete, **realistic but 100% synthetic** production environment for an e-commerce company ("ShopKart").
It is built so you can practice every tool in the DevOps toolchain on *real-looking* data with *real* problems hidden in it.

```
DevOps Pract Set/
├── shopkart-rootfs/      <- acts as "/" of the prod server ip-10-0-1-23 (Ubuntu 24.04 on EC2)
├── exercises/            <- 12 exercise sets, one per tool group (start here)
├── answers/              <- solutions, ground truth, incident timeline (SPOILERS)
├── generators/           <- Python scripts that (re)build all the big data files
└── setup-linux.sh        <- run on Linux/WSL/EC2: fixes permissions, symlinks, builds a `locate` DB
```

## 1. Quick start

**Windows (Git Bash)**: most of grep/sed/awk/find works directly:
```bash
cd "shopkart-rootfs"          # from now on "." is "/"
grep -c "Failed password" var/log/auth.log
```
**Linux / WSL / EC2 (recommended, because permissions, symlinks, `locate` and `systemctl` behave like real life):**
```bash
cp -a "DevOps Pract Set" ~/shopkart && cd ~/shopkart && bash setup-linux.sh
export R=~/shopkart/shopkart-rootfs          # "R" = the fake root; e.g. less $R/var/log/syslog
```
**Docker (any OS):** `docker run -it --rm -v "$PWD/shopkart-rootfs:/srv/rootfs" ubuntu:24.04 bash`

Regenerate or resize the data (deterministic, idempotent):
```bash
python generators/generate_all.py              # ~200 MB, ~1,400 files
python generators/generate_all.py --scale 0.3  # smaller
python generators/generate_all.py --scale 3    # 3x more log lines
```

## 2. The story (no spoilers)
ShopKart runs a monolith **order-service** on EC2 behind nginx and is mid-migration to **microservices on EKS**.
Between **2026-12-01 and 2026-12-22** several things went wrong: a bad deploy, a vulnerability scan, a database
outage, a security breach, an OOM kill, and a full disk. On **2026-12-14** the EKS platform also had a very bad day.
Your job: find out what happened from logs, metrics, traces and config, and fix the configs.
`answers/incident-timeline.md` has the full story. Don't open it until you're done!

## 3. Filesystem map (`shopkart-rootfs/` = `/`)

| Path | What's inside | Good for |
|---|---|---|
| `/var/log/nginx/access.log*` | ~100k requests over 3 rotated files (`.1`, `.2.gz`) | grep, awk, sort, uniq, zcat |
| `/var/log/nginx/error.log` | upstream timeouts, 502/504, scanner blocks, disk full | grep -E, sed |
| `/var/log/shopkart/order-service/{application,error}.log` | Spring Boot logs + multi-line Java stack traces | grep -A/-B, awk ranges |
| `/var/log/shopkart/{catalog-service,payment-service,recommender}/` | Node JSON, Go logfmt, gunicorn + Python tracebacks | jq, awk |
| `/var/log/syslog`, `auth.log`, `kern.log`, `cron.log`, `backup.log` | systemd, sshd brute force + breach, OOM killer, cron | security & ops forensics |
| `/var/log/otel/traces/traces-2026-12-14.ndjson` | **127k OpenTelemetry spans** across 10 microservices | distributed tracing |
| `/var/log/otel/logs/<service>/` | per-service logs (5 formats) correlated by `trace_id` | log/trace correlation |
| `/var/lib/prometheus/backfill/*.om` | 24h of RED, infra & business metrics (OpenMetrics) | Prometheus/Grafana |
| `/var/log/alertmanager/` | alerts fired on 2026-12-14 | on-call triage |
| `/var/lib/jenkins/jobs/*/builds/*/log` | Jenkins console logs (Maven, test, OOM failures) | CI troubleshooting |
| `/var/lib/docker/containers/*/` | docker json-file log | docker logs |
| `/var/tmp/diagnostics/2026-12-21/` | ps aux, df -h, du, ss -tulpn snapshots | system triage |
| `/etc/` | passwd, group, hosts, fstab, ssh, sudoers.d, nginx, systemd units, crontab, logrotate, sysctl, docker, otelcol | config review, vi/sed |
| `/var/spool/cron/crontabs/` | per-user crontabs (one is malicious) | cron |
| `/opt/scripts/` (+ `broken/`) | backup, healthcheck, deploy scripts, plus buggy scripts | bash |
| `/opt/shopkart/` | releases, DB seed SQL (Postgres & MySQL) | RDS |
| `/home/*/` | `.bash_history`, `.ssh`, `.aws`, k8s debug output, inventory CSVs, **workspace** | forensics, find |
| `/home/deploy/projects/shopkart-platform/` | **the monorepo**: 5 apps + Docker, K8s, Helm, Terraform, Ansible, AWS, Jenkins, GitHub Actions, Argo CD, observability | everything else |
| `/srv/aws/` | CloudTrail (gz, real S3 layout), ALB logs, VPC flow logs, EC2 JSON, IAM credential report, cost CSV, CloudWatch metrics, DynamoDB items, SQS DLQ messages, RDS logs | AWS CLI, jq |
| `/srv/shopkart/exports/` | 20k orders CSV, newsletter emails (dirty) | awk, sort, uniq |
| `/srv/observability/` | per-minute metrics CSVs, X-Ray segments, CloudWatch Logs export | observability |
| `/tmp`, `/var/tmp`, `/var/crash` | junk, swap/backup files, heap dump, a hidden miner | find, du |

## 4. Tool to exercise index

| Tools | Exercise file | Main data / config |
|---|---|---|
| vi, grep, sed, awk, find, locate, systemctl, SSH, curl, wget | `exercises/01-linux.md` | `/var/log`, `/etc`, whole tree |
| Bash, Cron | `exercises/02-bash-cron.md` | `/opt/scripts`, `/var/spool/cron` |
| Git, GitHub, Git Bash | `exercises/03-git-github.md` | `tools/make-git-history.sh`, `.github/` |
| Maven, Gradle, IntelliJ, Eclipse, Java, Spring Boot, React, Flask, Node.js, Go | `exercises/04-build-ide-apps.md` | `apps/`, Jenkins logs |
| Nginx | `exercises/05-nginx.md` | `/etc/nginx`, nginx logs |
| Docker, Dockerfile & multi-stage, Docker Hub, Compose, networking, BuildKit/Buildx | `exercises/06-docker.md` | `docker/`, `apps/*/Dockerfile` |
| Terraform | `exercises/07-terraform.md` | `terraform/` |
| Ansible, Ansible Vault | `exercises/08-ansible.md` | `ansible/` |
| AWS CLI, CloudFormation, EC2, EBS, S3, RDS, DynamoDB, ElastiCache, SQS, SNS, EventBridge, ECR, ECS, EKS, Beanstalk, Amplify, IAM, Identity Center, OIDC, VPC, Route 53, ALB, ASG, ACM, Secrets Manager, CodePipeline, CodeBuild | `exercises/09-aws.md` | `/srv/aws`, `aws/`, `terraform/` |
| Kubernetes, kubectl, eksctl, Helm, Karpenter, HPA, Metrics Server, Pod Identity, Secrets Store CSI, ASCP, EBS CSI, AWS LBC, ExternalDNS | `exercises/10-kubernetes.md` | `k8s/`, `helm/`, `/home/deploy/k8s-debug` |
| Jenkins, Groovy, GitHub Actions, Argo CD | `exercises/11-cicd.md` | `Jenkinsfile`, `jenkins/`, `.github/`, `argocd/` |
| Prometheus, Grafana, AMP, AMG, OpenTelemetry, ADOT, X-Ray, CloudWatch | `exercises/12-observability-troubleshooting.md` | `/var/log/otel`, `observability/` |

## 5. Safety notes
* All IPs are RFC 5737 documentation ranges or private ranges, the AWS account `123456789012` is fake, and
  the keys are AWS's published **example** keys (`AKIAIOSFODNN7EXAMPLE`). "Private keys" contain `DUMMY-NOT-A-REAL-KEY`.
* Some files are **deliberately insecure** (world-writable scripts, a malicious crontab, leaked keys). That's
  the point of the exercises. Don't copy them into a real system.
