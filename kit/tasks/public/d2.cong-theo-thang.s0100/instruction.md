File bảng tính `/app/files/data.xlsx` có sheet `Sổ chi` với hai bảng.

- **Bảng tổng hợp** ở A1:F8: cột A là kỳ kế toán dạng `MM/YYYY`, cột B là ngày chốt của kỳ, cột C tới F là bốn loại chi `Văn phòng phẩm`, `Đi lại`, `Tiếp khách`, `Đào tạo` (dòng 2 tới 8).
- **Nhật ký chi** có tiêu đề ở dòng 10: cột A là ngày phát sinh, cột B là số chứng từ (Số CT), cột C tới F là số tiền của bốn loại chi như trên, cột G là ghi chú (dòng 11 tới 67).

Điền C2:F8: với mỗi kỳ và mỗi loại chi, ghi tổng số tiền của loại đó trên các chứng từ thuộc kỳ, theo đúng các quy định sau:
1. Công ty **chốt sổ ngày 25**: kỳ `MM/YYYY` gồm các ngày từ ngày 26 của tháng liền trước tới hết ngày 25 của tháng MM (ví dụ kỳ `03/2026` là từ 26/02/2026 tới 25/03/2026). Dòng có ngày không thuộc kỳ nào của bảng tổng hợp thì bỏ qua.
2. Cột ngày được nhập bởi nhiều người: có ô là ngày thật của bảng tính, có ô là chữ dạng `05/03/2026`, `05-03-2026`, `5/3/2026` hoặc `2026-03-05`. Mọi ngày dạng chữ có thứ tự **ngày trước, tháng sau, năm cuối** (riêng dạng `YYYY-MM-DD` là năm, tháng, ngày).
3. Số tiền có ô là số, có ô là chữ như `1.250.000` hay `1.250.000 đ` (dấu chấm phân cách hàng nghìn, có thể có khoảng trắng thừa). Ô trống hoặc ô chỉ có `-` là 0.
4. Một chứng từ có thể bị **nhập hai lần** (cùng Số CT, cách ghi ngày hay số tiền có thể khác nhau): mỗi Số CT chỉ cộng **một lần**. Số CT có thể viết thường, có khoảng trắng hoặc gạch nối: `pc 0012`, `PC-0012` đều là `PC0012`.
5. **Phiếu hủy** là dòng để trống cột Số CT, có ghi chú cho biết chứng từ nào bị hủy, ví dụ `Hủy PC0012` (ghi chú do nhiều người gõ nên cách viết có thể khác; số tiền chép lại từ chứng từ gốc). Phiếu hủy **không cộng**, và chứng từ gốc mang số đó **cũng không cộng** (kể cả bản nhập trùng của nó), dù phiếu hủy nằm ở kỳ nào.
6. Chứng từ mà ghi chú cho biết đó là khoản **chi hộ** hoặc **tạm ứng chưa quyết toán** (không phải chi phí của công ty, dù ghi chú viết thế nào) thì **không cộng**. Ghi chú cho biết khoản đó đã quyết toán hoặc không phải chi hộ thì vẫn cộng bình thường.
Kỳ không có số tiền nào thì ghi 0. Kết quả ghi dạng số.

Không đổi ô nào khác và không thêm sheet. Lưu kết quả vào `/app/output/data.xlsx`.

Bộ chấm đọc giá trị cuối của file bạn lưu: bạn được dùng công thức, bộ chấm sẽ mở file bằng LibreOffice, tính lại mọi công thức rồi so giá trị kết quả như thường.
