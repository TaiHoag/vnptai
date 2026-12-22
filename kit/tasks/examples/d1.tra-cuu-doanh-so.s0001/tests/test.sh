#!/bin/bash
# Harbor chạy file này trong container chấm, sau khi đã chép artifacts về đúng đường dẫn gốc
# (/app/output/, /app/files/, /out/db_diff.jsonl). grade.py ghi /logs/verifier/reward.json.
python3 /tests/grade.py
