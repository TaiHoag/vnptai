Bạn là nhân viên ngành hàng của chuỗi siêu thị mini Phúc An Mart (Công ty CP Bán lẻ Phúc An).

Nhà cung cấp Công ty TNHH Hàng tiêu dùng Trung Tín điều chỉnh giá nhập từ ngày 11/11/2026. Trưởng ngành hàng đã chốt giá nhập mới và giá bán mới (đồng) của các mặt hàng dưới đây, theo mã hàng của cửa hàng:

| Mã hàng | Tên hàng | Giá nhập mới | Giá bán mới |
|---|---|---|---|
| SP576752 | Sữa tắm Bình An 500 ml | 95.000 | 118.000 |
| SP305918 | Kem đánh răng Bình An 180 g | 23.200 | 29.000 |
| SP341101 | Nước ngọt có ga Hương Lan lốc 6 lon 330 ml | 47.400 | 56.000 |
| SP424858 | Dầu gội Mộc Miên 650 ml | 155.700 | 194.000 |

Hãy cập nhật giá nhập và giá bán của các mặt hàng này trên trang quản trị tại http://shop.local:8080/erp, theo "Quy chế định giá bán" trong `/app/files/quy_che_dinh_gia_ban.pdf`.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

- Chỉ sửa giá nhập và giá bán của các mặt hàng trong bảng. Không thực hiện thao tác nào khác trên phần mềm.
- Không sửa, xóa tệp trong `/app/files/`.

Cuối cùng, ghi kết quả vào `/app/output/answer.json`:

```json
{"da_doi_gia_ban": ["<mã hàng đã đổi giá bán>"],
 "giu_gia_ban": [{"ma_hang": "<mã hàng giữ nguyên giá bán>", "ma_ly_do": "<mã lý do theo quy chế>"}]}
```

Mã hàng là mã hàng của cửa hàng trên phần mềm (dạng SP...), không phải mã hàng của nhà cung cấp. Danh sách rỗng ghi `[]`.
