# Cluster add-ons (Helm)
```bash
# AWS Load Balancer Controller
helm repo add eks https://aws.github.io/eks-charts
helm upgrade -i aws-load-balancer-controller eks/aws-load-balancer-controller -n kube-system \
  --set clusterName=shopkart-prod --set serviceAccount.name=aws-load-balancer-controller

# ExternalDNS (Route 53), only manage records for shop.example.com, never delete (upsert-only)
helm repo add external-dns https://kubernetes-sigs.github.io/external-dns/
helm upgrade -i external-dns external-dns/external-dns -n external-dns --create-namespace -f external-dns-values.yaml

# Secrets Store CSI Driver + AWS provider (ASCP)
helm repo add secrets-store-csi-driver https://kubernetes-sigs.github.io/secrets-store-csi-driver/charts
helm upgrade -i csi-secrets-store secrets-store-csi-driver/secrets-store-csi-driver -n kube-system --set syncSecret.enabled=true
helm repo add aws-secrets-manager https://aws.github.io/secrets-store-csi-driver-provider-aws
helm upgrade -i secrets-provider-aws aws-secrets-manager/secrets-store-csi-driver-provider-aws -n kube-system

# Karpenter
helm upgrade -i karpenter oci://public.ecr.aws/karpenter/karpenter -n karpenter --create-namespace \
  --set settings.clusterName=shopkart-prod --set settings.interruptionQueue=shopkart-prod
```
