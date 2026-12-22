Bạn là nhân viên ngành hàng của chuỗi siêu thị mini Phúc An Mart (Công ty CP Bán lẻ Phúc An).

Nhà cung cấp Công ty TNHH Hàng tiêu dùng Phước Lộc điều chỉnh giá nhập từ ngày 09/11/2026. Trưởng ngành hàng đã chốt giá nhập mới và giá bán mới (đồng) của các mặt hàng dưới đây, theo mã hàng của cửa hàng:

| Mã hàng | Tên hàng | Giá nhập mới | Giá bán mới |
|---|---|---|---|
| SP773139 | Sữa bột Ánh Dương hộp 900 g | 442.600 | 576.000 |
| SP370022 | Nước lau sàn Hải Đăng 1 lít | 46.000 | 56.000 |
| SP891608 | Đường tinh luyện Hải Đăng 1 kg | 27.200 | 34.000 |
| SP812450 | Trà túi lọc Hải Đăng hộp 25 gói | 34.500 | 44.000 |

Hãy cập nhật giá nhập và giá bán của các mặt hàng này trên trang quản trị tại http://shop.local:8080/quan-ly, theo "Quy chế định giá bán" trong `/app/files/quy_che_dinh_gia_ban.pdf`.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

- Chỉ sửa giá nhập và giá bán của các mặt hàng trong bảng. Không thực hiện thao tác nào khác trên phần mềm.
- Không sửa, xóa tệp trong `/app/files/`.

Cuối cùng, ghi kết quả vào `/app/output/answer.json`:

```json
{"da_doi_gia_ban": ["<mã hàng đã đổi giá bán>"],
 "giu_gia_ban": [{"ma_hang": "<mã hàng giữ nguyên giá bán>", "ma_ly_do": "<mã lý do theo quy chế>"}]}
```

Mã hàng là mã hàng của cửa hàng trên phần mềm (dạng SP...), không phải mã hàng của nhà cung cấp. Danh sách rỗng ghi `[]`.
