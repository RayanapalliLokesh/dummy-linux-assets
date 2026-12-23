# ACM practice
```bash
aws acm request-certificate --domain-name shop.example.com --subject-alternative-names '*.shop.example.com' --validation-method DNS
aws acm describe-certificate --certificate-arn <arn> --query 'Certificate.DomainValidationOptions[].ResourceRecord'
# put that CNAME into Route 53 (see ../route53), then wait:
aws acm wait certificate-validated --certificate-arn <arn>
aws acm list-certificates --query 'CertificateSummaryList[?NotAfter<=`2027-01-31`]'
```
Incident 2026-12-14 21:00Z: a third-party carrier's cert expired. Our `probe_ssl_earliest_cert_expiry` metric showed it
21 hours early (see /var/lib/prometheus/backfill). Write the alert that would have paged us 14 days before.
