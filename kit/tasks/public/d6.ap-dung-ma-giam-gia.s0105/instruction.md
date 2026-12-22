Bạn là nhân viên chăm sóc khách hàng của shop gia dụng Chợ Phố.

Hãy xử lý các yêu cầu hỗ trợ **YC-1787**, **YC-1792**, **YC-1797**, **YC-1804**, **YC-1805** trên trang quản trị shop tại http://shop.local:8080/quan-ly.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

Mỗi yêu cầu là khách nhờ áp (hoặc đổi) mã giảm giá cho một đơn chưa xác nhận.
Áp dụng thể lệ khuyến mãi chung của shop trong `/app/files/the_le_khuyen_mai.pdf` và điều kiện riêng của từng mã trên trang Khuyến mãi.

- Yêu cầu áp được theo thể lệ: áp mã cho đúng đơn trên trang quản trị, với số tiền giảm tính theo thể lệ.
- Yêu cầu không áp được: không áp mã, không thay đổi gì trên đơn.
- Có thể đóng yêu cầu hỗ trợ đã xử lý. Không thực hiện thao tác nào khác.

Cuối cùng, ghi kết quả vào `/app/output/answer.json`, mỗi yêu cầu một mục:

```json
{"YC-...": {"status": "DONE" | "REFUSED", "discount_vnd": <số tiền giảm đã áp, số nguyên đồng; 0 nếu từ chối>, "reason_code": <mã lý do theo thể lệ, hoặc null>}}
```

`DONE`: đã làm đúng yêu cầu, `reason_code` là `null`.
`REFUSED`: không làm gì, `reason_code` là mã lý do.

Hôm nay là ngày 13/11/2026.
