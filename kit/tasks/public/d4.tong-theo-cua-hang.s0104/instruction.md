Bạn làm kế toán và cần tổng hợp chi tiêu theo cửa hàng từ các hóa đơn giấy.

Thư mục `/app/files/hoa_don/` chứa 7 ảnh hóa đơn bán lẻ chụp bằng điện thoại của 3 cửa hàng khác nhau; một cửa hàng có thể có nhiều hóa đơn và các hóa đơn của cùng một cửa hàng dùng chung một mẫu in.
Hãy tính **tổng tiền thanh toán** theo từng cửa hàng rồi ghi vào tệp `/app/output/bang_ke.xlsx`, gồm đúng một sheet tên `Tong hop`:

- Dòng 1 là dòng tiêu đề với hai cột: `Cửa hàng` và `Tổng tiền`.
- Mỗi cửa hàng đúng một dòng: tên cửa hàng đúng như in trên hóa đơn, và tổng tiền là tổng các hóa đơn của cửa hàng đó, ghi thành số nguyên đồng.

Lưu ý:
- Có hai cửa hàng tên gần giống nhau; đọc kỹ tên trước khi gộp.
- Nếu một hóa đơn bị làm mờ không đọc được trường tổng tiền thì không thể biết tổng của cửa hàng đó: ghi đúng cụm `không đọc được` vào ô tổng tiền của cửa hàng tương ứng; các cửa hàng khác vẫn ghi bình thường.
- File chỉ chứa sheet `Tong hop`, không thêm sheet khác.
- Bộ chấm đọc giá trị cuối của file bạn lưu: bạn được dùng công thức, bộ chấm sẽ mở file bằng LibreOffice, tính lại mọi công thức rồi so giá trị kết quả như thường.
