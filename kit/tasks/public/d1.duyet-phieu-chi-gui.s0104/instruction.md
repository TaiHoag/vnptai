Bạn là kế toán trưởng của Công ty Cổ phần Vật tư Đông Đô.

Hãy xử lý **tất cả phiếu chi của Phòng Kinh doanh** đang chờ duyệt trên phần mềm duyệt phiếu chi đang mở sẵn trong trình duyệt Chromium trên màn hình desktop ảo (`http://gui.local:8000`, token nằm ở `/app/.gui_token`).

Cách tương tác màn hình desktop (`Authorization: Bearer <token>`):
- `GET http://gui.local:8000/v1/screenshot`: nhận ảnh màn hình 1280x720 (PNG).
- `POST http://gui.local:8000/v1/action`: gửi 1 thao tác JSON (`click`, `double_click`, `drag`, `type`, `key`, `scroll`, `wait`).

Các bước cần làm:
- Chromium đã đăng nhập sẵn vào trang danh sách phiếu chi; quy chế duyệt phiếu chi (PDF) có liên kết trên phần mềm.
- Đọc quy chế và mở từng phiếu chi đang chờ duyệt của **Phòng Kinh doanh** để kiểm tra số tiền và **con dấu, chữ ký** trên ảnh chứng từ của từng phiếu.
- Với mỗi phiếu của **Phòng Kinh doanh**: duyệt, hoặc từ chối kèm đúng mã lý do theo quy chế.
- Không thao tác lên phiếu của các phòng ban khác.

Cuối cùng, ghi báo cáo tổng hợp vào `/app/output/answer.json` đúng định dạng:

```json
{
  "da_duyet": ["PC-...."],
  "tu_choi": {"PC-....": "MA_LY_DO"},
  "tong_tien_duyet": 0
}
```
