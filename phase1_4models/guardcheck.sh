#!/bin/bash
set -eu
source "$(dirname "$0")/env.sh"
if test -f configs/authorization.json; then echo "Refuse offline negative test with live authorization"; exit 1; fi
for r in CO55 XS61 CF52 XA63; do
  if python manage.py probe "$r"; then exit 1; fi
done
if python manage.py single p1v2-gcd-CO55-r1-A; then exit 1; fi
if python manage.py resume; then exit 1; fi
if python manage.py single p1v2-dds-CO55-r1-A; then exit 1; fi
echo "guard checks passed"
