Bạn là trưởng **Phòng Kinh doanh** của Công ty Cổ phần Thiết bị An Phát.

Hãy xử lý **tất cả đơn nghỉ đang chờ duyệt của Phòng Kinh doanh** trên phần mềm nhân sự đang mở sẵn trong trình duyệt Chromium trên màn hình desktop ảo (`http://gui.local:8000`, token nằm ở `/app/.gui_token`).

Cách tương tác màn hình desktop (`Authorization: Bearer <token>`):
- `GET http://gui.local:8000/v1/screenshot`: nhận ảnh màn hình 1280x720 (PNG).
- `POST http://gui.local:8000/v1/action`: gửi 1 thao tác JSON (`click`, `double_click`, `drag`, `type`, `key`, `scroll`, `wait`).

Các bước cần làm:
- Chromium đã đăng nhập sẵn vào trang danh sách đơn nghỉ; quy chế nghỉ phép (PDF) có liên kết ngay đầu trang.
- Đọc quy chế, mở từng đơn đang chờ của **Phòng Kinh doanh**, đối chiếu với hồ sơ nhân viên, quỹ phép, lịch nghỉ lễ và giấy tờ đính kèm.
- Với mỗi đơn: duyệt, hoặc từ chối kèm đúng mã lý do theo quy chế.
- Không thao tác lên đơn của phòng ban khác.

Cuối cùng, ghi báo cáo vào `/app/output/answer.json` đúng định dạng:

```json
{
  "da_duyet": ["NP-...."],
  "tu_choi": {"NP-....": "MA_LY_DO"}
}
```

Hôm nay là ngày 10/08/2026.
