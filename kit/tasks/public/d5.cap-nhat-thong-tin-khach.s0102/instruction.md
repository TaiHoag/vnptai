Bạn là chuyên viên chăm sóc khách hàng của Công ty Cổ phần Thương mại Hòa Bình, thao tác qua màn hình desktop ảo (`http://gui.local:8000`, token ở `/app/.gui_token`).

Chromium trên màn hình đó đang mở sẵn phần mềm quản lý hồ sơ khách hàng của công ty (đã đăng nhập), gồm hộp thư và phần yêu cầu hỗ trợ:

1. Kiểm tra tất cả **yêu cầu cập nhật hồ sơ doanh nghiệp** đang mở trong phần yêu cầu hỗ trợ (bỏ qua yêu cầu không liên quan đến cập nhật hồ sơ như hỏi lịch giao hàng) để biết **mã số doanh nghiệp (MST)** hiện có của từng khách hàng.
2. Mở thư đề nghị cập nhật của từng khách hàng trong hộp thư và xem **Giấy chứng nhận đăng ký doanh nghiệp** đính kèm (nếu cùng một khách gửi nhiều thư, áp dụng bản mới nhất).
3. Đối chiếu giấy chứng nhận với hồ sơ hiện có (khung Luật Doanh nghiệp 2020):
   - Nếu giấy chứng nhận thiếu con dấu đỏ xác nhận → từ chối với mã `THIEU_DAU` (không đóng yêu cầu).
   - Nếu MST trên giấy chứng nhận khác MST trong hồ sơ hiện có → từ chối với mã `SAI_MST` (không đóng yêu cầu).
   - Nếu khớp MST và có con dấu đỏ xác nhận → chấp nhận (`CHAP_NHAN`), kiểm tra kỹ rồi **đóng yêu cầu** tương ứng trên phần mềm (không đóng nhầm yêu cầu từ chối hoặc yêu cầu ngoài phạm vi vì không mở lại được).
4. Trả lời đúng **1 thư** vào thư đề nghị mới nhất của từng khách hàng trong phạm vi bằng chức năng soạn thư của phần mềm (điền đủ người nhận, tiêu đề, mã thư được trả lời là mã `M-...` của thư mới nhất, và nội dung). Công cụ nhập gõ trực tiếp UTF-8 nên phải giữ nguyên dấu tiếng Việt ở 4 dòng nhãn (tuyệt đối **không** bỏ dấu thành ASCII kiểu `Ket qua cap nhat:`):
   - `Kết quả cập nhật: CHAP_NHAN | TU_CHOI`
   - `Mã khách hàng: <KH-...>`
   - `Mã lý do: <KHONG | SAI_MST | THIEU_DAU>`
   - `Địa chỉ mới: <địa chỉ trụ sở trên giấy chứng nhận nếu CHAP_NHAN, hoặc Không>`

Cuối cùng ghi `/app/output/answer.json`:
```json
{"khach_hang": {"KH-...": {"ket_qua": "CHAP_NHAN" | "TU_CHOI", "reason_code": null | "SAI_MST" | "THIEU_DAU", "dia_chi_moi": "..." | null}}}
```
