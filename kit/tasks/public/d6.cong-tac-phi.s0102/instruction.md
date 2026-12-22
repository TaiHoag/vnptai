Bạn là kế toán thanh toán của Công ty Cổ phần Thương mại Hòa Bình.

Hãy xử lý **tất cả đề nghị thanh toán công tác phí đang chờ duyệt của Phòng Kỹ thuật** trên phần mềm quản trị chứng từ tại http://erp.local:8080/.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

- Đối chiếu từng đề nghị, bảng kê chứng từ đính kèm (file PDF mở từ trang chi tiết của đề nghị) và hồ sơ nhân sự trên phần mềm với quy chế công tác phí trong `/app/files/quy_che_cong_tac_phi.pdf` và danh sách quyết định cử đi công tác của phòng trong `/app/files/danh_sach_quyet_dinh_cu_di.pdf`.
- Đề nghị đủ điều kiện: duyệt với đúng số tiền được thanh toán theo quy chế (số nguyên đồng). Đề nghị không đủ điều kiện: từ chối với đúng mã lý do theo quy chế.
- Chỉ xử lý đề nghị đang chờ duyệt của Phòng Kỹ thuật; không thực hiện thao tác nào khác trên phần mềm.

Cuối cùng, ghi báo cáo vào `/app/output/answer.json` đúng định dạng:

```json
{"tong_duyet": <tổng số tiền đã duyệt của các đề nghị trên, số nguyên đồng>, "tu_choi": {"<số đề nghị bị từ chối, vd. DN-0123>": "<mã lý do>"}}
```

Hôm nay là ngày 22/09/2026.
