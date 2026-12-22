Bạn là thủ kho của Công ty CP Thiết bị điện Hưng Long.

Hôm nay (17/11/2026) công ty nhận 3 phiếu giao hàng của nhà cung cấp; bản chụp của từng phiếu nằm trong `/app/files/phieu_giao/`.
Hãy xử lý các phiếu giao này trên trang quản trị tại http://shop.local:8080/admin theo quy trình nhập kho trong `/app/files/quy_trinh_nhap_kho.pdf`.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

- Tìm đơn mua ghi trên từng phiếu giao, lập phiếu nhập kho và đóng đơn mua đúng như quy trình yêu cầu.
- Phiếu giao không hợp lệ theo quy trình thì không nhập.
- Chỉ thao tác với các đơn mua ghi trên phiếu giao. Không thực hiện thao tác nào khác trên phần mềm.

Cuối cùng, ghi kết quả vào `/app/output/answer.json`:

```json
{"chenh_lech": [{"phieu_giao": "<số phiếu giao>", "ma_hang": "<mã hàng ghi trên phiếu giao>", "loai": "<mã chênh lệch theo quy trình>", "so_luong": <số>}],
 "tu_choi": [{"phieu_giao": "<số phiếu giao>", "ma_ly_do": "<mã lý do theo quy trình>"}],
 "tong_gia_tri_nhap": <tổng giá trị hàng đã nhập kho hôm nay theo quy trình, số nguyên đồng>}
```

Danh sách rỗng ghi `[]`.
