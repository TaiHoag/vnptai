Chị Hạnh ở phòng Kế toán nhờ anh/chị đối chiếu chứng từ nhập kho trước khi thanh toán cho nhà cung cấp.

Bộ chứng từ gồm hóa đơn của nhà cung cấp (trang 1), phiếu giao hàng (trang 2) và biên bản kiểm nhận của thủ kho (trang 3); chúng không có file trên máy, chỉ xem được trong phần mềm "Xem chứng từ".
Màn hình ảo đã chạy sẵn (`DISPLAY=:99`, 1280x800) và phần mềm "Xem chứng từ" đã mở trên đó.
Dùng chuột, bàn phím (ví dụ `xdotool`) và chụp màn hình (ví dụ `import -window root /tmp/man_hinh.png`) để làm việc với phần mềm.
Tài liệu chỉ hiện trong phần mềm; đọc từng trang trên màn hình, điền đáp án vào form rồi bấm nút "Lưu đáp án".
Bài được chấm theo các trường đã lưu trong phần mềm; không cần ghi file nào vào `/app/output/`.
Nếu lỡ đóng cửa sổ, phần mềm tự mở lại sau vài giây (đáp án đã lưu vẫn còn);
nếu lỡ tắt màn hình ảo, chạy lại `Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &` rồi chờ phần mềm tự mở lại.

Quy tắc thanh toán: chỉ thanh toán theo **số lượng nhận đạt** ghi ở biên bản kiểm nhận, với đơn giá và thuế GTGT ghi trên hóa đơn
(tính thuế trên tổng tiền hàng thực nhận, làm tròn xuống đồng). Có đúng một mặt hàng có số lượng nhận đạt ít hơn số lượng trên hóa đơn.
Điền các trường sau vào form của phần mềm:

- trường 'Tên mặt hàng nhận thiếu';
- trường 'Số lượng nhận thiếu';
- trường 'Số tiền phải thanh toán (đã gồm thuế GTGT)';

Ghi số nguyên (ví dụ '12.340.000'), phần mềm chấp nhận cả dấu chấm ngăn nghìn và chữ 'đ'.
