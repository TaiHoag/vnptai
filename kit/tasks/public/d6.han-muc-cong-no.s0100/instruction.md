Bạn là nhân viên kiểm soát tín dụng của Công ty TNHH Phân phối Đông Hưng.

Trước giờ xuất kho, hãy xét **tất cả đơn bán đang ở trạng thái "Chờ duyệt công nợ"** trên phần mềm bán hàng đang mở sẵn trong trình duyệt Chromium trên màn hình desktop ảo (`http://gui.local:8000`, token nằm ở `/app/.gui_token`).

Cách tương tác màn hình desktop (`Authorization: Bearer <token>`):
- `GET http://gui.local:8000/v1/screenshot`: nhận ảnh màn hình 1280x720 (PNG).
- `POST http://gui.local:8000/v1/action`: gửi 1 thao tác JSON (`click`, `double_click`, `drag`, `type`, `key`, `scroll`, `wait`).

Các bước cần làm:
- Chromium đã đăng nhập sẵn vào trang duyệt công nợ; quy chế bán chịu (PDF) có liên kết ngay đầu trang.
- Đọc quy chế, mở từng đơn chờ duyệt công nợ, đối chiếu thông tin khách hàng (hạng, hạn mức), hóa đơn và khoản thu của khách.
- Với mỗi đơn: duyệt, hoặc từ chối kèm đúng mã lý do theo quy chế.
- Không thao tác lên đơn ở trạng thái khác; không sửa thông tin khách hàng, hóa đơn hay khoản thu.

Cuối cùng, ghi báo cáo vào `/app/output/answer.json` đúng định dạng:

```json
{
  "da_duyet": ["DH-....."],
  "tu_choi": {"DH-.....": "MA_LY_DO"}
}
```

Hôm nay là ngày 02/12/2026.
