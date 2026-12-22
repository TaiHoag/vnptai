Bạn là nhân viên chăm sóc khách hàng của shop Chợ Phố.

Hãy xử lý yêu cầu hỗ trợ **YC-900** trên trang quản trị shop tại http://shop.local:8080/quan-ly.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

Đối chiếu yêu cầu với chính sách hoàn tiền của shop trong `/app/files/chinh_sach_hoan_tien.pdf`.

- Sản phẩm được hoàn theo chính sách: tạo phiếu hoàn tiền trên trang quản trị cho đúng sản phẩm, đúng số tiền và đúng lý do, ghi chú là mã yêu cầu hỗ trợ; mỗi sản phẩm một phiếu.
- Sản phẩm không được hoàn: không tạo phiếu, không sửa đơn hàng.
- Không thực hiện thao tác nào khác ngoài những việc trên.

Cuối cùng, ghi kết quả vào `/app/output/answer.json` đúng định dạng:

```json
{"status": "DONE" | "REFUSED" | "PARTIAL", "refund_vnd": <tổng số tiền đã hoàn, số nguyên, 0 nếu không hoàn>, "reason_code": <mã lý do theo chính sách, hoặc null>}
```

`DONE`: hoàn được mọi sản phẩm khách yêu cầu. `REFUSED`: không hoàn sản phẩm nào. `PARTIAL`: chỉ hoàn được một phần; khi đó `reason_code` là mã lý do của phần không được hoàn.

Hôm nay là ngày 04/09/2026.
