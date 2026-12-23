#!/bin/bash
# BROKEN SCRIPT - find and fix at least 8 bugs. (answers/broken-files.md)
THRESHOLD = 90
EMAIL=oncall@shopkart.example

for line in $(df -h | tail -n +2); do
    usage=$(echo $line | awk '{print $5}' | tr -d %)
    mount=$(echo $line | awk '{print $6}')
    if [ $usage -gt $THRESHOLD ]
        echo "Disk $mount at $usage%" | mail -s "Disk alert on $HOSTNAME" $EMAIL
    fi
done

cleanup_old_logs() {
    find /var/log/shopkart -name *.log -mtime +30 -exec rm {} \;
}
cleanup_old_logs()
echo "done" > /var/log/disk-alert.log
