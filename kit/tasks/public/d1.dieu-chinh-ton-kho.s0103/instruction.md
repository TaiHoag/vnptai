Bạn là kế toán kho của Công ty CP Phân phối Hàng tiêu dùng Hòa Bình.

Cuối ngày 30/11/2026, Kho Hòa Khánh (KHO-HK) đã kiểm kê hàng hóa; kết quả là Biên bản kiểm kê số BBKK-2611-HK (bản chụp `/app/files/bien_ban_kiem_ke/trang_01.png`).
Hôm nay là 08/12/2026. Hãy xử lý kết quả kiểm kê này trên trang quản trị tại http://shop.local:8080/admin, theo "Quy chế kiểm kê" trong `/app/files/quy_che_kiem_ke.pdf`.
Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

- Với mỗi mã hàng chênh lệch theo quy chế, lập phiếu điều chỉnh kiểm kê ghi số biên bản trên phần mềm.
- Không thực hiện thao tác nào khác trên phần mềm.
- Không sửa, xóa tệp trong `/app/files/`.

Cuối cùng, ghi kết quả vào `/app/output/answer.json`:

```json
{"dieu_chinh": [{"ma_hang": "<mã hàng>", "so_luong": <số lượng điều chỉnh có dấu>, "phan_loai": "<mã phân loại theo quy chế>"}],
 "loai_khoi_bien_ban": [{"dong": <số thứ tự dòng trên biên bản>, "ma_ly_do": "<mã lý do theo quy chế>"}],
 "tong_gia_tri_chenh_lech": <số nguyên đồng, có dấu>}
```

Danh sách rỗng ghi `[]`.
