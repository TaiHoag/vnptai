Bạn làm kế toán cho một chuỗi cửa hàng và cần nhập liệu một hóa đơn mua hàng.

Thư mục `/app/files/hoa_don/` chứa vài ảnh hóa đơn bán lẻ chụp bằng điện thoại của nhiều cửa hàng khác nhau.
Trong các ảnh đó có **ba** hóa đơn của **Cửa hàng tiện lợi An Phát** (tên trên ảnh có thể in hoa toàn bộ), lập vào ba ngày khác nhau; cần nhập **hóa đơn lập ngày 20/10/2026**.
Hãy tìm đúng hóa đơn đó rồi ghi vào tệp `/app/output/ket_qua.csv` (mã hóa UTF-8, chuẩn CSV, có dòng tiêu đề) đúng một dòng dữ liệu với năm cột:

| ten_cua_hang | dia_chi | thoi_gian | tong_tien | tong_ca_ba_hoa_don |
|---|---|---|---|---|
| tên cửa hàng in trên hóa đơn | địa chỉ cửa hàng | thời gian bán, dạng dd/mm/yyyy hh:mm | tổng tiền thanh toán, số nguyên đồng | tổng tiền thanh toán của cả ba hóa đơn của cửa hàng này trong thư mục, số nguyên đồng |

Lưu ý:
- Giá trị chứa dấu phẩy thì đặt trong dấu ngoặc kép theo chuẩn CSV.
- Có một hóa đơn của cửa hàng khác có tên gần giống; đọc kỹ tên trước khi ghi.
- Nếu một trường trên hóa đơn bị làm mờ không đọc được, ghi đúng cụm `không đọc được` ở cột đó; các trường còn lại vẫn phải ghi.
- Cột `tong_ca_ba_hoa_don` có cộng cả hóa đơn đích: nếu tổng tiền của hóa đơn đích bị mờ không đọc được thì cột này cũng ghi `không đọc được`.
- Chỉ ghi đúng một dòng dữ liệu; dòng thừa sẽ làm mất điểm.
