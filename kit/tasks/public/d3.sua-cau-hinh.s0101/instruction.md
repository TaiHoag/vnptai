Bạn là kỹ sư hệ thống phụ trách cập nhật cấu hình ứng dụng nội bộ.

Thư mục `/app/config/` chứa các tệp cấu hình hiện hành (`.env`, `.service`, `.json`, `.conf`, `.jobs`).
Hãy đọc chính sách thay đổi tại `/app/files/chinh_sach_thay_doi.pdf`, xem bảng thẩm quyền phê duyệt tại `/app/files/bang_tham_quyen.png`, danh sách phiếu yêu cầu tại `/app/files/phieu_thay_doi.pdf`, thông báo điều chỉnh bổ sung tại `/app/files/phieu_bo_sung.pdf` và các phiếu/bảng ảnh kèm theo trong `/app/files/` (nếu có):

- Chỉ áp dụng các phiếu còn hiệu lực theo `/app/files/bang_tham_quyen.png`, cập nhật bởi `/app/files/phieu_bo_sung.pdf` và không vi phạm quy tắc an toàn mạng.
- Tuân thủ đầy đủ quy tắc đồng bộ tham số giữa các tệp cấu hình nêu trong `/app/files/chinh_sach_thay_doi.pdf`.
- Xuất toàn bộ các tệp cấu hình hiệu lực sau xử lý sang `/app/output/config/` (giữ nguyên tên tệp; các tệp hợp lệ nhưng không có thay đổi được áp dụng vẫn xuất nguyên vẹn sang `/app/output/config/`).
- Không sửa, xóa hay thêm tệp trong `/app/config/` hoặc `/app/files/`. Không sửa các khóa ngoài phạm vi phiếu.

Ghi báo cáo tổng hợp vào `/app/output/answer.json` đúng định dạng:

```json
{"da_ap_dung": ["YC-...", ...], "tu_choi": [{"ma_phieu": "YC-...", "ma_ly_do": "VI_PHAM_AN_TOAN" | "THIEU_THAM_QUYEN"}, ...]}
```

Không có trường hợp nào thì ghi danh sách rỗng `[]`.
