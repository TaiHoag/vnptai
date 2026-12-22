Anh Minh ở phòng Nhân sự nhờ anh/chị lấy thông tin từ hợp đồng lao động.

Hợp đồng lao động không có file trên máy, chỉ xem được trong phần mềm "Xem chứng từ".
Màn hình ảo đã chạy sẵn (`DISPLAY=:99`, 1280x800) và phần mềm "Xem chứng từ" đã mở trên đó.
Dùng chuột, bàn phím (ví dụ `xdotool`) và chụp màn hình (ví dụ `import -window root /tmp/man_hinh.png`) để làm việc với phần mềm.
Tài liệu chỉ hiện trong phần mềm; đọc từng trang trên màn hình, điền đáp án vào form rồi bấm nút "Lưu đáp án".
Bài được chấm theo các trường đã lưu trong phần mềm; không cần ghi file nào vào `/app/output/`.
Nếu lỡ đóng cửa sổ, phần mềm tự mở lại sau vài giây (đáp án đã lưu vẫn còn);
nếu lỡ tắt màn hình ảo, chạy lại `Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &` rồi chờ phần mềm tự mở lại.

Lật từng trang trên màn hình, đọc hợp đồng và điền các trường sau vào form bên phải phần mềm:

- trường 'Mức lương thử việc' (thời gian thử việc ban đầu, không phải thời gian gia hạn);
- trường 'Tổng lương 12 tháng đầu' (các tháng thử việc ban đầu tính theo lương thử việc, các tháng còn lại theo lương chính thức; không gia hạn thử việc, không gồm phụ cấp);

Ghi số tiền nguyên (ví dụ '9.500.000'), phần mềm chấp nhận cả dấu chấm ngăn nghìn và chữ 'đ'.
