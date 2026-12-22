Bạn là nhân viên ngành hàng của chuỗi siêu thị mini Phúc An Mart (Công ty CP Bán lẻ Phúc An).

Nhà cung cấp Công ty TNHH Phân phối Phước Lộc vừa gửi thông báo điều chỉnh giá nhập, hiệu lực từ ngày 26/11/2026 (bản PDF: `/app/files/thong_bao_gia/thong_bao_dieu_chinh_gia.pdf`).
Hãy cập nhật giá nhập và giá bán của các mặt hàng trong thông báo trên trang quản trị tại http://shop.local:8080/erp, theo "Quy chế định giá bán" trong `/app/files/quy_che_dinh_gia_ban.pdf`.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

- Mỗi dòng của thông báo ứng với một mặt hàng của chính nhà cung cấp này; tìm mặt hàng theo cách quy chế quy định.
- Chỉ sửa giá nhập và giá bán của các mặt hàng trong thông báo. Không thực hiện thao tác nào khác trên phần mềm.
- Không sửa, xóa tệp trong `/app/files/`.

Cuối cùng, ghi kết quả vào `/app/output/answer.json`:

```json
{"da_doi_gia_ban": ["<mã hàng đã đổi giá bán>"],
 "giu_gia_ban": [{"ma_hang": "<mã hàng giữ nguyên giá bán>", "ma_ly_do": "<mã lý do theo quy chế>"}]}
```

Mã hàng là mã hàng của cửa hàng trên phần mềm (dạng SP...), không phải mã hàng của nhà cung cấp. Danh sách rỗng ghi `[]`.
