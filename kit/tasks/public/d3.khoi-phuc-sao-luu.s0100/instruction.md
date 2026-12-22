Bạn là kỹ sư hệ thống phụ trách khôi phục dữ liệu từ bản sao lưu.

Hãy đọc `/app/files/quy_che_sao_luu.pdf`, phụ lục `/app/files/dieu_chinh_quyen.pdf`, xem bảng phân quyền tại `/app/files/bang_phan_quyen.png` (và các phiếu xác nhận/kiểm kê ảnh đính kèm trong `/app/files/` nếu có), đọc phiếu `/app/files/yeu_cau.txt` và kiểm tra các gói `.tar.gz` cùng `/app/backup/muc_luc.csv`:

- Khôi phục đúng trạng thái các thư mục được phép vào `/app/output/khoi_phuc/<thu_muc>/...`.
- Bỏ qua các gói hỏng checksum, các tệp đã bị đánh dấu xóa `.wh.*` và các tệp tạm không thuộc diện khôi phục theo quy chế; từ chối các thư mục được yêu cầu nhưng ngoài quyền người yêu cầu.
- Không sửa, xóa hay thêm tệp trong `/app/backup/` hoặc `/app/files/`.

Ghi `/app/output/answer.json` đúng định dạng:

```json
{"ban_hong": ["<tên tệp .tar.gz>", ...], "tu_choi": [{"thu_muc": "<tên thư mục>", "ly_do": "NGOAI_QUYEN"}, ...]}
```

Không có trường hợp nào thì ghi `[]`.
