#!/bin/bash
# BROKEN: works when run by hand, silently does nothing from cron. Why? (several reasons)
#   hint: think about cron's working directory, PATH, environment and quoting.
cd reports
for f in `ls *.csv`
do
  gzip $f
  aws s3 cp $f.gz s3://shopkart-reports/$(date +%Y/%m/%d)/
done
# cleans up the staging area (DANGER: what happens if REPORT_DIR is empty?)
rm -f $REPORT_DIR/*.gz
