#!/bin/bash
# BROKEN: should print total revenue per city from /srv/shopkart/exports/orders-2026-12.csv
# for DELIVERED orders only, sorted by revenue desc. Output is wrong. Fix it.
file=/srv/shopkart/exports/orders-2026-12.csv
cat $file | grep DELIVERED | awk -F' ' '{sum[$3]+=$11} END {for (c in sum) print c, sum}' | sort
