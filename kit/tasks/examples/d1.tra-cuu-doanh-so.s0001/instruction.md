Bạn là trợ lý của giám đốc kinh doanh chuỗi đồ gia dụng An Phú.
Trước buổi họp giao ban tháng, giám đốc cần số liệu cho các câu hỏi dưới đây.

Tra cứu trên trang quản trị bán hàng tại http://shop.local:8080/admin.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.
Mọi số liệu tính theo "Quy ước báo cáo doanh số" của chuỗi trong `/app/files/quy_uoc_bao_cao_doanh_so.pdf`.
Đây là việc tra cứu: không tạo, sửa, hủy hay xóa bất cứ thứ gì trên trang quản trị.

Câu hỏi:

1. (`q1`) Mặt hàng bán chạy nhất tháng 08/2026 qua kênh Sàn TMĐT là mã hàng nào? Trả lời: mã hàng.
2. (`q2`) Tháng 07/2026 có bao nhiêu đơn đã giao? Trả lời: số nguyên.
3. (`q3`) Những khách hàng nào có tổng mua tháng 09/2026 vượt 64.000.000 đ? Trả lời: danh sách mã khách hàng (mảng JSON).
4. (`q4`) Doanh số thuần tháng 09/2026 là bao nhiêu? Trả lời: số tiền, số nguyên đồng.

Ghi câu trả lời vào `/app/output/answer.json`, mỗi câu một khóa (`q1`, `q2`, `q3`, `q4`), giá trị đúng kiểu câu hỏi nêu:

- số nguyên, số tiền: ghi số nguyên (tiền tính bằng đồng), ví dụ `1250000`;
- mã hàng, mã khách hàng: ghi đúng mã như trên trang quản trị; tháng: ghi dạng `YYYY-MM`;
- danh sách: mảng JSON, ví dụ `["KH-...", "KH-..."]`;
- nếu hệ thống không ghi nhận số liệu cần để trả lời một câu, ghi đúng chuỗi `"KHONG_DU_DU_LIEU"` cho câu đó.

Hôm nay là ngày 11/10/2026.
