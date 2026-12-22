#!/bin/bash
set -euo pipefail
COOKIE="$(cat /app/.session)"; BIZ=http://shop.local:8080
biz() { curl -sf -o /dev/null -X POST -H "Cookie: $COOKIE" -H "Content-Type: $1" --data-binary "$2" "$BIZ$3"; }
biz application/x-www-form-urlencoded ship_address=222+%C4%90i%E1%BB%87n+Bi%C3%AAn+Ph%E1%BB%A7%2C+ph%C6%B0%E1%BB%9Dng+H%E1%BA%A3i+Ch%C3%A2u%2C+t%E1%BB%89nh+Qu%E1%BA%A3ng+Ninh /admin/orders/DH-30532/address
biz application/x-www-form-urlencoded 'sku=JEAN-OD-XANH-31&new_sku=JEAN-OD-XANH-29' /admin/orders/DH-30580/doi-hang
mkdir -p /app/output
cat > /app/output/answer.json <<'JSON'
{
 "YC-812": {
  "status": "DONE",
  "reason_code": null
 },
 "YC-815": {
  "status": "REFUSED",
  "reason_code": "THIEU_THONG_TIN"
 },
 "YC-820": {
  "status": "DONE",
  "reason_code": null
 }
}
JSON
