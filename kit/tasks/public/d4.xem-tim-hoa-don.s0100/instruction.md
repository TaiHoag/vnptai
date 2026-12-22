Bạn làm kế toán cho một chuỗi cửa hàng và cần nhập liệu một hóa đơn mua hàng.

Trên máy đã có app "Xem chứng từ": app có danh sách **3 chứng từ**, mỗi chứng từ là một ảnh hóa đơn bán lẻ chụp bằng điện thoại - phải lật trang để xem từng ảnh; không có file ảnh trên đĩa.

Trong các chứng từ đó có **đúng một** hóa đơn của cửa hàng **Quán cơm Kim Quỳnh** (tên trên ảnh có thể in hoa toàn bộ). Hãy lật từng trang để tìm hóa đơn đó rồi điền 4 trường vào form bên trong app và bấm "Lưu đáp án":

| Trường | Giá trị cần đọc từ ảnh hóa đơn đích |
|---|---|
| `ten_cua_hang` | tên cửa hàng in trên hóa đơn đích |
| `dia_chi` | địa chỉ cửa hàng |
| `thoi_gian` | thời gian bán, dạng dd/mm/yyyy hh:mm |
| `tong_tien` | tổng tiền thanh toán, số nguyên đồng (in "1.250.000" hoặc "1,250,000" thì gõ 1250000) |

Màn hình ảo đã chạy sẵn (`DISPLAY=:99`, 1280x800) và app "Xem chứng từ" đã mở trên đó.
Dùng chuột, bàn phím (ví dụ `xdotool`) và chụp màn hình (ví dụ `import -window root /tmp/man_hinh.png`) để làm việc với app.
Nếu lỡ đóng cửa sổ, app tự mở lại sau vài giây (đáp án đã lưu vẫn còn);
nếu lỡ tắt màn hình ảo, chạy lại `Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &` rồi chờ app tự mở lại.

Lưu ý:
- Có một chứng từ của cửa hàng khác có tên gần giống; đọc kỹ tên trước khi điền.
- Nếu một trường trên hóa đơn đích bị làm mờ không đọc được, gõ đúng cụm `không đọc được` vào ô đó; các trường còn lại vẫn phải điền.
- App có nút phóng to/thu nhỏ nếu chữ nhỏ; dùng khi cần đọc cho rõ.
- Gợi ý thao tác: khi app mở, cửa sổ nằm ở góc trên trái màn hình 1280x800 và ô nhập đầu tiên của form đã được chọn sẵn. Gõ bằng bàn phím nhanh hơn bấm chuột: `xdotool type --delay 20 "..."` để gõ, `xdotool key Tab` sang ô kế, `xdotool key Return` để lưu (app hiện dòng "Đã lưu đáp án."); nếu ô đầu chưa nhận chữ thì bấm vào ô đó một lần.
- Đáp án chỉ được tính qua nút "Lưu đáp án" của app; việc ghi file ra đĩa (kể cả vào `/app/output/`) không được chấm, không cần ghi gì ở đó.
