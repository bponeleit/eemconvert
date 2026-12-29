#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ -n "${VIRTUAL_ENV:-}" ] && type deactivate >/dev/null 2>&1; then
    deactivate
fi

rm -rf venv
python3 -m venv venv
# shellcheck source=/dev/null
source venv/bin/activate
pip install wheel
pip install -r requirements.txt
pip freeze -r requirements.txt | grep -v '^pkg-resources==' > requirements-frozen.txt
