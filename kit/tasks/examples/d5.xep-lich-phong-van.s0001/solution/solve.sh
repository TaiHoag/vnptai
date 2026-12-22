#!/bin/bash
set -euo pipefail
COOKIE="$(cat /app/.session)"
reply() { curl -sf -o /dev/null -H "Cookie: $COOKIE" --data-urlencode to="$1" --data-urlencode subject="Thông báo lịch phỏng vấn" \
  --data-urlencode in_reply_to="$2" --data-urlencode body="$3" http://mail.local:8080/mail/send; }
reply minhanh.ng@gmail.com M-304 "Lịch phỏng vấn: 2026-06-08 08:30-09:30"
reply quockhanh.tr@gmail.com M-305 "Lịch phỏng vấn: 2026-06-06 14:30-15:30"
reply thuphuong.le@gmail.com M-306 "Lịch phỏng vấn: 2026-06-06 09:30-10:30"
mkdir -p /app/output
cat > /app/output/lich_phong_van.json <<'JSON'
[{"ma_uv": "UV-01", "ngay": "2026-06-08", "gio": "08:30-09:30"}, {"ma_uv": "UV-02", "ngay": "2026-06-06", "gio": "14:30-15:30"}, {"ma_uv": "UV-03", "ngay": "2026-06-06", "gio": "09:30-10:30"}]
JSON
cat > /app/output/answer.json <<'JSON'
{"da_xep": ["UV-01", "UV-02", "UV-03"], "chua_xep": []}
JSON
