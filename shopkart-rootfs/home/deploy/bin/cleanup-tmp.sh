#!/usr/bin/env bash
find /tmp /var/tmp -xdev -type f \( -name '*.tmp' -o -name '*.swp' \) -mtime +7 -print -delete 2>/dev/null
