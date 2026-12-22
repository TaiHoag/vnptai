Bạn là nhân viên kế toán thanh toán của Công ty Cổ phần Thiết bị Minh Khang. Hãy xét 12 đề nghị thanh toán cho nhà cung cấp.

Tài liệu trong `/app/files/`:

- `quy_che_thanh_toan.pdf`: quy chế xét duyệt thanh toán.
- `de_nghi_tt.xlsx`: sheet "Đề nghị", "Hợp đồng", "Nghiệm thu", "Hóa đơn".
- `hop_thu/`: thư gửi Phòng Tài chính - Kế toán. Nhiều cập nhật, ủy quyền và đính chính chỉ có trong thư; một đề nghị có thể có nhiều thư và thư sau có thể thu hồi thư trước.

Ghi kết quả vào `/app/output/ket_qua.csv` (UTF-8, phân cách bằng dấu phẩy), mỗi đề nghị một dòng:

```
Mã đề nghị,Quyết định,Số tiền duyệt,Mã lý do
```

- Quyết định: `DUYET` hoặc `TU_CHOI`.
- Số tiền duyệt: số nguyên đồng sau khi trừ phạt và tạm ứng (không âm); hồ sơ bị từ chối ghi `0`.
- Mã lý do: khi duyệt ghi `DUYET_DU` (không bị phạt và không có tạm ứng) hoặc `DUYET_KHAU_TRU` (có trừ phạt hoặc trừ tạm ứng); khi từ chối ghi mã đầu tiên không đạt theo thứ tự Điều 1 -> Điều 2 -> Điều 3 (`TAM_GIU_CONG_NO`, `HOA_DON_KHONG_HOP_LE`, `THIEU_NGHIEM_THU`).

Không sửa file trong `/app/files/`.
