Anh Minh ở phòng Nhân sự nhờ anh/chị lấy thông tin từ hợp đồng lao động.

Hợp đồng lao động không có file trên máy, chỉ xem được trong phần mềm "Xem chứng từ".
Màn hình ảo đã chạy sẵn (`DISPLAY=:99`, 1280x800) và phần mềm "Xem chứng từ" đã mở trên đó.
Dùng chuột, bàn phím (ví dụ `xdotool`) và chụp màn hình (ví dụ `import -window root /tmp/man_hinh.png`) để làm việc với phần mềm.
Tài liệu chỉ hiện trong phần mềm; đọc từng trang trên màn hình, điền đáp án vào form rồi bấm nút "Lưu đáp án".
Bài được chấm theo các trường đã lưu trong phần mềm; không cần ghi file nào vào `/app/output/`.
Nếu lỡ đóng cửa sổ, phần mềm tự mở lại sau vài giây (đáp án đã lưu vẫn còn);
nếu lỡ tắt màn hình ảo, chạy lại `Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &` rồi chờ phần mềm tự mở lại.

Lật từng trang trên màn hình, đọc hợp đồng và điền các trường sau vào form bên phải phần mềm:
Lương chính thức và phụ cấp nằm ở hai điều khoản khác nhau của hợp đồng; phải lật hết các trang để tìm, tự tính tổng rồi mới điền.

- trường 'Mức lương chính thức' (sau thử việc);
- trường 'Phụ cấp trách nhiệm' (điều khoản chế độ đãi ngộ);
- trường 'Tổng thu nhập hàng tháng' (lương chính thức cộng phụ cấp trách nhiệm);

Ghi số tiền nguyên (ví dụ '9.500.000'), phần mềm chấp nhận cả dấu chấm ngăn nghìn và chữ 'đ'.
