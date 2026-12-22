File bảng tính `/app/files/data.xlsx` có hai sheet. Ở `Dữ liệu` (dòng 1 tới 23, không có tiêu đề), cột A là mã nhân viên, cột B là các đơn nhân viên đó chốt, ghi chung trong một ô.

Ở sheet `Kết quả` dựng danh sách **mỗi dòng một đơn** (không phải đếm số đơn): cột A là mã nhân viên, cột B là **số hiệu** của đơn đó ghi **dạng số** (không phải chữ), ví dụ ô `ĐH-105, #255` của `NV99` cho hai dòng `NV99 | 105` và `NV99 | 255`. Dòng 1 của `Kết quả` là tiêu đề `Mã nhân viên`, `Số hiệu đơn`; danh sách bắt đầu từ dòng 2 và không có gì khác trên sheet đó. Quy định:
1. Các đơn trong một ô ngăn nhau bằng xuống dòng, dấu phẩy hoặc dấu chấm phẩy; bỏ khoảng trắng thừa và phần rỗng.
2. Một đơn có thể viết kèm tiền tố `ĐH`, `DH` hoặc `#`, có hoặc không có dấu `-` (ví dụ `ĐH-120`, `DH120`, `#120` đều là đơn số hiệu 120). Số hiệu đơn là phần số.
3. Một đơn có thể kèm ghi chú trong ngoặc phía sau. Đọc ghi chú **theo nghĩa**: ghi chú cho biết đơn đã hủy hoặc không thành (kể cả khi không có chữ `hủy`) thì **bỏ qua** đơn đó; ghi chú khác (ví dụ `(không hủy)`, `(giao gấp)`) vẫn giữ đơn.
4. Trong cùng một nhân viên, đơn nào lặp lại chỉ ghi **một lần**, ở vị trí lần xuất hiện đầu tiên.
5. Giữ thứ tự các nhân viên và, trong một nhân viên, giữ thứ tự các đơn. Nhân viên không có đơn nào (hoặc mọi đơn đều bị bỏ) vẫn có đúng một dòng, cột B để trống.

Không đổi sheet `Dữ liệu` và không thêm sheet. Lưu kết quả vào `/app/output/data.xlsx`.

Bộ chấm đọc giá trị cuối của file bạn lưu: bạn được dùng công thức, bộ chấm sẽ mở file bằng LibreOffice, tính lại mọi công thức rồi so giá trị kết quả như thường.
