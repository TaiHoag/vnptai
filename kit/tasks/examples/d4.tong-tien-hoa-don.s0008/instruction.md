Bạn làm việc tại quầy thanh toán của một cửa hàng và cần nhập liệu hóa đơn giấy.

Thư mục `/app/files/hoa_don/` có đúng một ảnh hóa đơn bán lẻ: tệp `HD_5953.png`.
Hãy đọc ảnh và ghi kết quả vào tệp `/app/output/ket_qua.csv` (mã hóa UTF-8, phân cách bằng dấu phẩy, có dòng tiêu đề `truong,gia_tri`), gồm đúng ba dòng dữ liệu:

| truong | gia_tri |
|---|---|
| `tong_tien` | tổng tiền thanh toán in trên hóa đơn, ghi thành số nguyên đồng (ví dụ in "1.250.000" hoặc "1,250,000" thì ghi 1250000) |
| `ngay` | ngày bán ghi trên hóa đơn, dạng dd/mm/yyyy (hóa đơn có ghi kèm giờ thì chỉ lấy phần ngày) |
| `tong_so_luong` | tổng số lượng hàng: cộng cột `SL` của mọi dòng hàng trong bảng (không tính dòng tổng), ghi thành số nguyên |

Lưu ý: chỉ ghi đúng ba dòng trên; dòng khác hoặc dòng lặp sẽ làm mất điểm.
