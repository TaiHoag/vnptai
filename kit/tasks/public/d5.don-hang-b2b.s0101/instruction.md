Bạn là nhân viên bán hàng doanh nghiệp của Công ty Cổ phần Thương mại Hòa Bình.

Hãy xử lý **các thư nhận được trong ngày 16/08/2026** ở hộp thư của phần mềm quản trị bán hàng tại http://shop.local:8080/admin (đơn đặt hàng và thông báo nội bộ có thể nằm trong thân thư hoặc trong tệp đính kèm, mở từ thư).
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request; hộp thư và phần đơn hàng dùng chung một phiên.

- Đối chiếu bảng giá `/app/files/bang_gia.xlsx` cùng các thông báo cập nhật mới nhất trong hộp thư (nhóm giá khách hàng, mặt hàng tạm ngừng bán nếu có; thông báo mới nhất trong hộp thư ghi đè dữ liệu cũ trong bảng tính). Không sửa `/app/files/bang_gia.xlsx`.
- Với mỗi khách có đơn đặt hàng hiệu lực cuối cùng: tạo **một** đơn mới trong phần đơn hàng của phần mềm, đúng mã hàng, số lượng và đơn giá theo nhóm giá hiện hành của khách (bỏ qua mặt hàng đã tạm ngừng bán).
- Với mỗi khách có đặt hàng hoặc yêu cầu báo tổng tiền: gửi thư trả lời (ghi đúng mã thư mới nhất của khách làm thư được trả lời), trong thân thư bắt buộc có một dòng riêng dạng `Tổng cộng: <số tiền> đ`.
- Thư chỉ hỏi giá hoặc nhắc việc thì không tạo đơn. Không thực hiện thao tác nào khác.

Cuối cùng, ghi `/app/output/answer.json` đúng định dạng (danh sách rỗng nếu không có):

```json
{"gia_lech": [<mã hàng mà đơn giá khách ghi trong đơn đặt hàng khác bảng giá>], "khong_nhan": [<mã hàng khách đặt nhưng không nhận đặt>]}
```

Với đơn đặt hàng có tệp phụ lục `PL-*.csv` và sheet `Sổ giao hàng`, tuân thủ đầy đủ quy tắc tính phần còn giao trong `/app/files/quy_che_ban_hang.pdf`.
