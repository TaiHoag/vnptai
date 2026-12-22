Bạn là nhân viên quản lý tài liệu của công ty.

Thư mục `/app/chia_se/` chứa nhiều tệp tài liệu của các dự án với tên tệp đặt tự do.
Hãy đọc quy định chi tiết tại `/app/files/quy_che_don_dep.pdf` cùng các phụ lục và danh mục dự án trong `/app/files/` (nếu có) để phân loại, lọc bỏ bản cũ/trùng/chưa ban hành và lưu các bản hợp lệ vào `/app/output/da_sap_xep/` (không sửa, xóa, đổi tên hay thêm tệp trong `/app/chia_se/`).

Ghi `/app/output/answer.json` đúng định dạng (đường dẫn tương đối trong `/app/chia_se/`):

```json
{"trung_lap": [["<đường dẫn 1>", "<đường dẫn 2>"], ...], "giu_lai": ["<đường dẫn>", ...]}
```

Không có trường hợp nào thì ghi `[]`.
