Bạn là chuyên viên mua sắm của Công ty Cổ phần Thương mại Hòa Bình.

Hãy mở hộp thư đang hiển thị sẵn trên Chromium ở màn hình desktop ảo (`http://gui.local:8000`, token nằm ở `/app/.gui_token`) để đọc thư yêu cầu xét báo giá kèm **Quy chế mua sắm (PDF)** và xem các **báo giá** đính kèm trong từng thư của nhà cung cấp:

- Kiểm tra từng báo giá theo quy chế (đủ chữ ký và con dấu đỏ, còn hiệu lực tới ngày xét, đáp ứng thời hạn giao hàng).
- Chọn một nhà cung cấp hợp lệ có tổng chi phí giao đủ cho các kho thấp nhất; đọc số lượng mỗi kho trong thư yêu cầu và cách tính trong Điều 4 (các báo giá hợp lệ nhưng giá cao hơn **không** đưa vào danh sách bị loại).
- Trả lời đúng **1 thư tờ trình** vào thư yêu cầu của trưởng phòng bằng chức năng soạn thư của phần mềm (điền đủ người nhận, tiêu đề, mã thư được trả lời và nội dung), viết đúng tiếng Việt có dấu 3 dòng nhãn bắt buộc:
  - `Nhà cung cấp đề xuất: <NCC-...>`
  - `Tổng giá trị: <số nguyên> đồng`
  - `Báo giá bị loại: <NCC-... cách nhau dấu phẩy, hoặc Không>`

Ghi `/app/output/answer.json` (mỗi mã lý do trong `bi_loai` phải viết đúng theo mã quy định trong Quy chế mua sắm PDF; không đưa báo giá hợp lệ bị thua về giá vào `bi_loai`):
```json
{"de_xuat": "NCC-...", "tong_gia_tri": 0, "bi_loai": {"NCC-...": "MA_LY_DO"}}
```
