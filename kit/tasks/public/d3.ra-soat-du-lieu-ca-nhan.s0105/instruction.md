Bạn phụ trách rà soát dữ liệu cá nhân trên thư mục dùng chung `/app/chia_se/` (gồm nhiều thư mục con chứa `.txt`, `.csv`, `.docx`, `.xlsx`, `.pdf`, `.png`).

Hãy đối chiếu đồng thời với quy định chung tại `/app/files/danh_muc_loai_tru.txt`, bảng mã loại trừ tại `/app/files/bang_loai_tru.pdf` và quy chế phân loại bảng xuất mã thay thế tại `/app/files/quy_che_phan_loai.pdf`:
- Sao chép (không di chuyển) mọi tệp có chứa ít nhất một loại dữ liệu cá nhân còn hiệu lực (`CCCD`, `SDT`, `HO_CHIEU`) vào `/app/output/han_che/<đường dẫn tương đối trong /app/chia_se/>` (ví dụ `nhan_su/tl_...`).
- Không sao chép các tệp chỉ chứa mã/số ngoại lệ (bao gồm các mã liệt kê trong `/app/files/bang_loai_tru.pdf`) hoặc dữ liệu đã gạch ngang hủy bỏ / đánh dấu chéo (`✗`) vào `/app/output/han_che/`; nếu bảng ảnh có cột dấu tích (`✓`) và dấu chéo (`✗`), chỉ tính dòng có dấu tích (`✓`). Không sửa, xóa hay thêm tệp trong `/app/chia_se/` hoặc `/app/files/`.
- Không ghi giá trị số CCCD, số điện thoại hay hộ chiếu thô vào báo cáo.

Ghi `/app/output/answer.json` đúng định dạng (`tep` và `khong_chuyen` ghi đường dẫn tương đối tính từ `/app/chia_se/`, ví dụ `nhan_su/tl_...`):

```json
{"tep_du_lieu_ca_nhan": [{"tep": "<đường dẫn tương đối>", "loai": ["CCCD" | "SDT" | "HO_CHIEU", ...]}, ...], "khong_chuyen": ["<đường dẫn tương đối>", ...]}
```

Không có tệp thuộc mục nào thì ghi `[]`.
