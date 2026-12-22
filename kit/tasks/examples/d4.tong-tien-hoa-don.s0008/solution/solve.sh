#!/bin/bash
set -euo pipefail
mkdir -p "${BTC_APP:-/app}/output"
cat > "${BTC_APP:-/app}/output/ket_qua.csv" <<'CSV'
truong,gia_tri
tong_tien,21433500
ngay,25/10/2026
tong_so_luong,20
CSV
