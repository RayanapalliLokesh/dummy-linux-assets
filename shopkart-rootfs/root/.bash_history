apt update && apt upgrade -y
systemctl daemon-reload
systemctl enable --now shopkart-order
useradd -m -s /bin/bash test
echo 'test:test123' | chpasswd
nginx -t && systemctl reload nginx
