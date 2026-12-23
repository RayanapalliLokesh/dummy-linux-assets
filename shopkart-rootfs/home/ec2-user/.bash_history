df -h
du -sh /var/* | sort -h
sudo du -sh /var/backups/*
sudo ls -lh /var/backups | head
sudo rm -f /var/backups/shopkart-20261201.tar.gz /var/backups/shopkart-20261202.tar.gz
df -h /var
sudo systemctl status shopkart-order
sudo journalctl -u shopkart-order --since "2026-12-20 13:50" --until "2026-12-20 14:10"
dmesg -T | grep -i oom
free -m
