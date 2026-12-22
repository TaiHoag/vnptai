Anh Phú ở phòng Mua hàng nhờ anh/chị lọc danh sách hàng hóa mua sắm để làm báo cáo quý IV.

Trên máy có danh sách hàng hóa `/app/files/danh_sach.pdf`.
Lọc các dòng thỏa cả hai điều kiện: ngày mua trong tháng 11/2026 và số lượng từ 5 trở lên (cột Số lượng).
Ghi kết quả vào file `/app/output/ket_qua.csv`, mỗi dòng một mặt hàng theo khuôn `ma,ten,gia`:
`ma` là mã hàng, `ten` là tên hàng, `gia` là số nguyên ở cột Thành tiền (bỏ dấu chấm ngăn nghìn và chữ 'đ').

Giữ nguyên mã và tên như trong danh sách. Không cần dòng tiêu đề. Không sửa file PDF gốc.
