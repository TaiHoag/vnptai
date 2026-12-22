#!/bin/bash
set -euo pipefail
python3 -c 'import openpyxl' 2>/dev/null || pip install -q --disable-pip-version-check openpyxl==3.1.5
python3 /solution/solve.py --spec /solution/answer.json
