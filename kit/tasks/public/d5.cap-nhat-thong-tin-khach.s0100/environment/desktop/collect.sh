#!/bin/sh
set -eu
python3 /opt/env/env_api.py export-log > /out/action_log.tmp
mv /out/action_log.tmp /out/action_log.jsonl
