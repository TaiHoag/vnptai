Chị Thủy ở phòng Tài chính nhờ anh/chị lấy số liệu từ bản báo cáo tóm tắt.

Báo cáo không có file trên máy, chỉ xem được trong phần mềm "Xem chứng từ".
Màn hình ảo đã chạy sẵn (`DISPLAY=:99`, 1280x800) và phần mềm "Xem chứng từ" đã mở trên đó.
Dùng chuột, bàn phím (ví dụ `xdotool`) và chụp màn hình (ví dụ `import -window root /tmp/man_hinh.png`) để làm việc với phần mềm.
Tài liệu chỉ hiện trong phần mềm; đọc từng trang trên màn hình, điền đáp án vào form rồi bấm nút "Lưu đáp án".
Bài được chấm theo các trường đã lưu trong phần mềm; không cần ghi file nào vào `/app/output/`.
Nếu lỡ đóng cửa sổ, phần mềm tự mở lại sau vài giây (đáp án đã lưu vẫn còn);
nếu lỡ tắt màn hình ảo, chạy lại `Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &` rồi chờ phần mềm tự mở lại.

Đọc các trang trên màn hình và điền các trường sau vào form bên phải phần mềm:

- trường 'Tỷ suất lợi nhuận năm 2026 (%) = lợi nhuận sau thuế chia doanh thu thuần' (ghi phần trăm với hai chữ số thập phân, ví dụ '8,25' hoặc '8.25');
- trường 'Số hiệu báo cáo in ở trang đầu' (ghi nguyên văn số hiệu);
- trường 'Chi nhánh có doanh thu năm 2026 cao nhất trong bảng doanh thu theo chi nhánh' (ghi nguyên văn tên chi nhánh như trong bảng).
