Chị Hạnh (trưởng phòng Nhân sự) nhờ anh/chị xử lý các **đơn xin nghỉ phép của phòng Marketing** trong tuần 53/2026 (28/12/2026 - 03/01/2027) trên phần mềm "Chấm công".

Đơn nghỉ phép nằm ở tab "Đơn nghỉ phép"; bảng trực của cả tuần (ca trực ký hiệu TR) nằm ở tab "Bảng công" (không có tệp bảng trực trên máy). Chỉ xử lý đơn nghỉ phép, không sửa gì ở tab "Bảng công".
Màn hình ảo đã chạy sẵn (`DISPLAY=:99`, 1280x800) và phần mềm "Chấm công" đã mở trên đó.
Dùng chuột, bàn phím (ví dụ `xdotool`) và chụp màn hình (ví dụ `import -window root /tmp/man_hinh.png`) để làm việc với phần mềm;
dữ liệu chỉ xem và sửa được qua phần mềm.
Nếu lỡ đóng cửa sổ, phần mềm tự mở lại sau vài giây (thao tác đã lưu vẫn còn);
nếu lỡ tắt màn hình ảo, chạy lại `Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &` rồi chờ phần mềm tự mở lại.

Quy chế nghỉ phép của công ty nằm ở `/app/files/quy_che_nghi_phep.pdf`.
Với mỗi đơn **của phòng Marketing** (cột "Phòng"; đơn của phòng khác không thuộc việc này, không được đụng tới):

- đơn hợp lệ theo quy chế: bấm "Duyệt";
- đơn vi phạm quy chế: bấm "Từ chối" và chọn đúng một mã lý do trong `HET_NGAY_PHEP`, `THU_VIEC_CHUA_DUYET`, `NOI_KY_LE`, `TRUNG_CA_TRUC`.

Mọi đơn của phòng Marketing đều phải được xử lý; đơn đã xử lý không sửa lại được.

Sau cùng ghi file `/app/output/answer.json` với hai số nguyên:

```json
{"so_don_duyet": <số đơn đã duyệt>, "so_don_tu_choi": <số đơn đã từ chối>}
```
