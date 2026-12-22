Bạn là nhân viên phụ trách hồ sơ dự thầu của Công ty Cổ phần Thương mại Hòa Bình.

Hãy mở hộp thư trên phần mềm tại http://mail.local:8080/quan-ly (bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session`, dạng `session=...`, gửi kèm cookie này trong mọi request) để đọc thư mời thầu cùng **mọi tệp đính kèm (mở từ thư)**, bao gồm phụ lục đính chính và công văn làm rõ HSMT nếu có, rồi đối chiếu với các tài liệu trong `/app/ho_so/`:

- Sao chép các tài liệu hợp lệ, đáp ứng đủ tiêu chuẩn kỹ thuật và thời hạn hiệu lực theo yêu cầu vào `/app/output/ho_so_du_thau/<tên tệp nộp bắt buộc>` (nếu tài liệu có bảng đối chiếu kèm dấu tích `✓` và dấu chéo `✗`, chỉ áp dụng dòng có dấu tích `✓` và bỏ qua dòng có dấu chéo `✗`).
- Không đưa tài liệu hết hiệu lực, chưa đủ điều kiện hoặc ngoài danh mục vào gói; bản trùng nội dung chỉ nộp một bản. Không sửa, xóa hay thêm tệp trong `/app/ho_so/`.
- Trả lời đúng **1 thư** vào thư mời thầu gốc từ ban mời thầu trên hộp thư đó (ghi đúng mã thư mời thầu gốc làm thư được trả lời), có hai dòng nhãn bắt buộc:
  - `Số tài liệu hợp lệ: <số nguyên>`
  - `Tài liệu hết hạn hoặc thiếu: <mã loại cách nhau dấu phẩy, hoặc Không>`

Ghi báo cáo `/app/output/answer.json`:
```json
{"hop_le": ["<mã>", ...], "het_han": ["<mã>", ...], "trung_lap": [["<tên tệp gốc 1>", "<tên tệp gốc 2>"], ...]}
```
