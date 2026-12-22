Bạn là nhân viên chăm sóc khách hàng của Công ty Cổ phần Thương mại Hòa Bình.

Hôm nay là ngày **22/08/2026**. Hãy xử lý tất cả **yêu cầu kiểm tra bảo hành** đang mở trên phần mềm quản trị tại http://shop.local:8080/admin (bỏ qua các yêu cầu không liên quan đến bảo hành).
Yêu cầu hỗ trợ, đơn hàng và hộp thư đều nằm trong phần mềm này. Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

1. Đọc thư tương ứng của khách hàng trong hộp thư để lấy **số serial** thiết bị (có thể nằm trong thân thư hoặc trong tem thiết bị đính kèm, mở từ thư).
2. Tra cứu đơn hàng tương ứng trên phần mềm để lấy trạng thái đơn, sản phẩm (SKU) và **ngày giao hàng thực tế**.
3. Đối chiếu với `/app/files/so_bao_hanh.xlsx` (không chỉnh sửa tệp này, gồm sheet `ChinhSach` và `LichSuSua`) cùng tài liệu chính sách bổ sung trong `/app/files/` (nếu có).
4. Áp quy tắc xác định kết quả bảo hành (theo khung Luật Thương mại 2005 và Luật Bảo vệ quyền lợi người tiêu dùng 2023):
   - Đơn hàng chưa giao (không có ngày giao hoặc trạng thái khác `Đã giao`) hoặc `Đã hủy` → `KHONG_DU_DIEU_KIEN`, hạn bảo hành là `Không áp dụng` (`null` trong JSON); **không đóng ticket** để bộ phận vận hành theo dõi.
   - Đơn `Đã giao`: nếu ngày hết hạn tính theo quy chế và lịch sử sửa/đổi mới >= **22/08/2026** → `CON_HAN`, ngược lại → `HET_HAN`; với hai trường hợp này phải **đóng yêu cầu** (ticket) tương ứng trên phần mềm.
   - Cách đếm ngày: hạn bảo hành là mốc khởi điểm (ngày giao thực tế, trừ khi tài liệu chính sách bổ sung quy định mốc khác) cộng đủ số tháng bảo hành theo lịch, giữ nguyên ngày trong tháng (ví dụ 15/03/2025 cộng 12 tháng là 15/03/2026; tháng đích không có ngày đó thì lấy ngày cuối tháng), rồi cộng số ngày sửa chữa được gia hạn (nếu có). Số ngày của một lần sửa là `Ngày trả` trừ `Ngày nhận` (nhận 01/03, trả 05/03 là 4 ngày). Hạn bảo hành là ngày cuối cùng còn được bảo hành, nên hạn đúng bằng hôm nay vẫn là `CON_HAN`.
5. Gửi đúng **1 thư trả lời** cho mỗi yêu cầu bảo hành trong phạm vi (đúng địa chỉ của khách, ghi đúng mã thư gốc làm thư được trả lời) gồm 2 dòng nhãn bắt buộc:
   - `Trạng thái bảo hành: CON_HAN | HET_HAN | KHONG_DU_DIEU_KIEN`
   - `Hạn bảo hành: <YYYY-MM-DD hoặc Không áp dụng>`

Cuối cùng ghi `/app/output/answer.json`:
```json
{"yeu_cau": {"YC-...": {"trang_thai": "...", "han_bao_hanh": "YYYY-MM-DD" | null, "dong_ticket": true | false}}}
```

Lưu ý tem thiết bị: trên tệp đính kèm, chỉ dùng dòng số serial có dấu tích (`✓`); bỏ qua dòng có dấu chéo (`✗`).
