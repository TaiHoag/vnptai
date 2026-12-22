#!/bin/bash
set -euo pipefail
mkdir -p /app/output
cat > /app/output/data_import.csv <<'CSV'
ma_kh,ho_ten,don_vi,ngay_dang_ky,nhom
KH-101,Hồ Thị Thu Thủy,Công ty Cổ phần Thương mại Hòa Bình,2024-11-07,VIP
KH-102,Dương Mạnh Cường,Phòng Kinh doanh Miền Bắc,2025-04-06,PHO_THONG
KH-103,Ngô Thị Thanh Hương,Công ty Cổ phần Thương mại Hòa Bình,2025-11-07,DAI_LY
KH-104,Trần Thị Bích Ngọc,Chi nhánh Đà Nẵng,2023-12-22,VIP
KH-105,Trịnh Mai Phương,Công ty TNHH Thiết bị Sao Mai,2023-12-23,DOANH_NGHIEP
KH-106,Hồ Thị Thu Thủy,Công ty Cổ phần Thương mại Hòa Bình,2023-03-03,DAI_LY
KH-107,Chu Văn Khánh,Trung tâm Dịch vụ Kỹ thuật,2025-05-04,DOANH_NGHIEP
KH-108,Tạ Quang Huy,Phòng Hành chính Tổng hợp,2025-11-24,DAI_LY
CSV
cat > /app/output/answer.json <<'JSON'
{"dong_loai": []}
JSON
