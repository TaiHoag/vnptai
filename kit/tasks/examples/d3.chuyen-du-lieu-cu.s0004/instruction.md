Bạn phụ trách chuyển đổi dữ liệu khách hàng từ phần mềm cũ sang hệ thống mới.

Thư mục `/app/du_lieu_cu/` chứa các tệp xuất bằng bảng mã tiếng Việt cũ; `/app/files/mau_nhap.csv` là mẫu cột đích, `/app/files/huong_dan_chuyen_doi.txt` nêu quy tắc loại dòng lỗi và `/app/files/bang_ma_chuyen_doi.pdf` cung cấp bảng ánh xạ hex sang Unicode cho TCVN3, VNI-Windows, VISCII và CP1258 (không cài thêm gói ngoài nếu không có sẵn trên PyPI).

- Hợp nhất các dòng hợp lệ vào `/app/output/data_import.csv` (mã UTF-8, đúng cột của mẫu nhập, ngày dạng `YYYY-MM-DD`).
- Không đưa dòng hỏng hoặc trùng khóa vào `data_import.csv`; không sửa, xóa hay thêm tệp trong `/app/du_lieu_cu/` hoặc `/app/files/`.
- Ghi danh sách dòng bị loại vào `/app/output/answer.json` (theo tên tệp và số thứ tự dòng gốc tính cả dòng tiêu đề = 1):

```json
{"dong_loai": [{"nguon": "<tên tệp>", "dong": <số dòng>, "ly_do": "<MÃ_LÝ_DO>"}, ...]}
```

Không có dòng bị loại thì ghi `{"dong_loai": []}`.

Trước khi xuất CSV, áp dụng các phiếu hiệu chỉnh theo sổ duyệt tại ngày chốt 2026-08-09 đúng quy chế tại `/app/files/quy_che_chot_so.pdf`. Danh sách `dong_loai` chỉ kê các dòng nguồn bị loại, không kê phiếu hiệu chỉnh.
