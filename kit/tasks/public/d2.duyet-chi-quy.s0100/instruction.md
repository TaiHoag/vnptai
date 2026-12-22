Chị Hạnh (kế toán trưởng) nhờ anh/chị xử lý các phiếu chi đề nghị của **tuần 45/2026** (từ thứ Hai 02/11/2026 đến Chủ nhật 08/11/2026) trên phần mềm "Sổ quỹ".

Các phiếu chi chỉ xem được trong phần mềm (ảnh từng phiếu hiện ở khung giữa khi chọn một dòng trong danh sách); không có file nào trên máy.
Màn hình ảo đã chạy sẵn (`DISPLAY=:99`, 1280x800) và phần mềm "Sổ quỹ" đã mở trên đó.
Dùng chuột, bàn phím (ví dụ `xdotool`) và chụp màn hình (ví dụ `import -window root /tmp/man_hinh.png`) để làm việc với phần mềm;
dữ liệu chỉ xem và sửa được qua phần mềm.
Nếu lỡ đóng cửa sổ, phần mềm tự mở lại sau vài giây (thao tác đã lưu vẫn còn);
nếu lỡ tắt màn hình ảo, chạy lại `Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &` rồi chờ phần mềm tự mở lại.

Quy chế chi tiền mặt của công ty nằm ở `/app/files/quy_che_chi_tien_mat.pdf`.
Với mỗi phiếu **của tuần 45** (cột "Ngày"; phiếu của tuần khác không thuộc việc này, không được đụng tới):

- phiếu hợp lệ theo quy chế: bấm nút duyệt;
- phiếu vi phạm quy chế: bấm nút từ chối và chọn đúng một mã lý do trong `VUOT_HAN_MUC`, `THIEU_CHUNG_TU`, `DA_HUY`, `VUOT_SO_DU`.

Mọi phiếu của tuần 45 đều phải được xử lý (duyệt hoặc từ chối); phiếu đã xử lý không sửa lại được.

Sau cùng ghi file `/app/output/answer.json` với hai số nguyên:

```json
{"tong_da_duyet": <tổng số tiền các phiếu đã duyệt, đồng>, "so_phieu_tu_choi": <số phiếu đã từ chối>}
```
