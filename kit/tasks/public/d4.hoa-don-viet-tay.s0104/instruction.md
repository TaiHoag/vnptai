Bạn là kế toán của Công ty TNHH Thương mại Ánh Dương.

Thư mục `/app/files/phieu_thu/` chứa ảnh chụp các phiếu thu tiền mặt viết tay.
Hãy nhập các phiếu thu này vào sổ quỹ: ghi file `/app/output/phieu_thu.csv` (UTF-8, phân cách bằng dấu phẩy, có dòng tiêu đề), mỗi phiếu thu đúng một dòng, gồm các cột:

| so_phieu | ngay | nguoi_nop | so_tien | ly_do |
|---|---|---|---|---|
| số phiếu ghi trên phiếu, giữ nguyên các chữ số 0 ở đầu | ngày lập phiếu, dạng dd/mm/yyyy | họ và tên người nộp tiền, có dấu | số tiền, số nguyên đồng | lý do nộp |

- Theo quy định kế toán của Công ty: khi số tiền viết bằng số và số tiền viết bằng chữ trên phiếu không khớp nhau, ghi theo số tiền viết bằng chữ.
- Nhiều ảnh của cùng một phiếu thu (cùng số phiếu) chỉ nhập một lần.
