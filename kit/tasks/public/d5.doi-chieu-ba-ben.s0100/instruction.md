Bạn là kế toán thanh toán của Công ty Cổ phần Thương mại Hòa Bình.

Hãy thực hiện **đối chiếu ba bên** tại ngày chốt **2026-08-11** cho tất cả phiếu chi đang chờ duyệt của **Phòng Mua sắm** trên phần mềm quản trị tại http://shop.local:8080/quan-ly (tuyệt đối không đụng phiếu chi của phòng khác).
Phiếu chi, phiếu kho và hộp thư đều nằm trong phần mềm này. Bạn đã đăng nhập sẵn: cookie phiên nằm trong file `/app/.session` (dạng `session=...`), gửi kèm cookie này trong mọi request.

1. Đọc quy chế chi tiết trong `/app/files/quy_che_doi_chieu.pdf` (quy tắc đọc đơn mua, tính thực nhập kho ròng, lọc sổ phân bổ `/app/files/hoa_don_da_tt.csv`, và thứ tự ưu tiên mã lý do). Không chỉnh sửa tệp trong `/app/files/`.
2. Kiểm tra Đơn đặt mua hàng `/app/files/don_mua/PO-*.pdf`, các phiếu kho và hộp thư trên phần mềm (hóa đơn XML `HD_*.xml` đính kèm thư của nhà cung cấp, mở từ thư).
3. Duyệt hoặc từ chối từng phiếu chi của Phòng Mua sắm theo quy chế; với **mỗi phiếu chi bị từ chối**, gửi đúng **1 thư trả lời** nhà cung cấp (đúng địa chỉ người gửi, ghi đúng mã thư gốc làm thư được trả lời) gồm 3 dòng nhãn:
   - `Kết quả đối chiếu: TU_CHOI`
   - `Mã lý do: <SAI_MST | TRUNG_HOA_DON | NHAP_THIEU | LECH_DON_GIA>`
   - `Số phiếu chi: <PC-...>`

Cuối cùng ghi `/app/output/answer.json` (trong `hoa_don_lech`, liệt kê số hóa đơn `SHDon` của tất cả các phiếu chi bị từ chối thuộc mọi mã lý do):
```json
{"phieu_chi": {"PC-...": {"status": "Đã duyệt" | "Từ chối", "reason_code": null | "...", "con_lai": <số đồng nguyên tính từ XML>, "but_toan": [<mã dòng sổ đã tính>, ...]}}, "hoa_don_lech": ["0000..."]}
```
