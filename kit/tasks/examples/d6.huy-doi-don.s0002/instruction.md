Bạn là nhân viên chăm sóc khách hàng của shop Thời trang Mộc An.

Hãy xử lý các yêu cầu hỗ trợ **YC-812**, **YC-815**, **YC-820** trên trang quản trị shop tại http://shop.local:8080/admin.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

Áp dụng chính sách hủy, đổi đơn của shop trong `/app/files/chinh_sach_huy_doi_don.pdf`.

- Yêu cầu làm được theo chính sách: thực hiện trên trang quản trị đúng như khách yêu cầu.
- Yêu cầu không làm được: không thay đổi gì trên đơn hàng.
- Có thể đóng yêu cầu hỗ trợ đã xử lý. Không thực hiện thao tác nào khác.

Cuối cùng, ghi kết quả vào `/app/output/answer.json`, mỗi yêu cầu một mục:

```json
{"YC-...": {"status": "DONE" | "REFUSED" | "PARTIAL", "reason_code": <mã lý do theo chính sách, hoặc null>}}
```

`DONE`: đã làm hết yêu cầu, `reason_code` là `null`.
`REFUSED`: không làm gì, `reason_code` là mã lý do.
`PARTIAL`: chỉ làm được một phần, `reason_code` là mã lý do của phần không làm được.

Hôm nay là ngày 04/11/2026.
