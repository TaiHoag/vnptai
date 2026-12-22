#!/bin/bash
# Harbor chạy file này trong container chấm, sau khi đã chép artifacts về /app/output/. Ghi /logs/verifier/reward.json.
python3 -m btc_sheet.grade
