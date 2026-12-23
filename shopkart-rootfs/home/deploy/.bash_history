cd /opt/shopkart
ls -la releases/
./opt/scripts/deploy.sh 2.4.0
sudo /opt/scripts/deploy.sh 2.4.0
tail -f /var/log/shopkart/order-service/error.log
grep -c NullPointerException /var/log/shopkart/order-service/error.log
sudo /opt/scripts/deploy.sh 2.3.1
kubectl get pods -n shopkart
kubectl describe pod -n shopkart cart-service-6f8c9d7b5-k2x9p
kubectl logs -n shopkart cart-service-6f8c9d7b5-k2x9p --previous
aws sts get-caller-identity --profile legacy
aws s3 ls s3://shopkart-backups-123456789012/db/ --profile legacy
export DB_PASSWORD='ChangeMe_prod_123'
psql -h shopkart-db.cluster-abc123.us-east-1.rds.amazonaws.com -U shopkart_app shopkart
git -C ~/projects/shopkart-platform log --oneline -5
