Bạn là kỹ sư vận hành hệ thống.

Thư mục `/app/logs/` chứa các tệp nhật ký dịch vụ (gồm cả tệp xoay vòng và nén `.gz`).
Hãy đọc toàn bộ tài liệu quy chế, phụ lục vận hành và các bảng/phiếu ảnh đính kèm trong `/app/files/` (bao gồm `quy_che_nhat_ky.pdf`, `bang_dich_vu_va_bao_tri.png` và các phụ lục/phiếu điều chỉnh đi kèm nếu có), tổng hợp dữ liệu ngày **2026-03-12 theo giờ Việt Nam (UTC+7)** và ghi báo cáo vào `/app/output/answer.json` (không sửa, xóa hay thêm tệp trong `/app/logs/` hoặc `/app/files/`).

Định dạng `/app/output/answer.json`:

```json
{
  "ngay_bao_cao": "2026-03-12",
  "tong_loi": <số nguyên>,
  "theo_dich_vu": {"<tên dịch vụ>": <số lỗi>, ...},
  "su_co": [{"dich_vu": "<tên>", "ma_loi": "<ERR-xxx>", "thoi_diem_vn": "2026-03-12 HH:MM:SS"}, ...],
  "khoang_thieu": [{"dich_vu": "<tên>", "tu_gio_vn": "2026-03-12 HH:00", "den_gio_vn": "2026-03-12 HH:00"}, ...]
}
```

Không có sự cố hoặc khoảng thiếu thì ghi `[]`.
