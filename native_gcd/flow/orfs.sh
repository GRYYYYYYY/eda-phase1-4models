#!/bin/bash
# Each invocation can start in a fresh, non-login shell.
set -e
source /OpenROAD-flow-scripts/env.sh >/dev/null
export PLATFORM_DIR=/app/pdk
export OMP_NUM_THREADS=2
cd /app
case "$1" in
    tcl) shift; exec openroad -no_init -threads 2 -exit "$@" ;;
    python) shift; exec openroad -no_init -threads 2 -python -exit "$@" ;;
    *) exec "$@" ;;
esac
