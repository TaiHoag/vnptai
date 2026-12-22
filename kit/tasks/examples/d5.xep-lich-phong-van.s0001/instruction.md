Bạn là chuyên viên tuyển dụng của Công ty Cổ phần Thương mại Hòa Bình.

Hãy đọc toàn bộ thư trong hộp thư `http://mail.local:8080/mail` (cookie phiên ở `/app/.session`), các sheet trong `/app/files/lich_trong.xlsx`, thông báo ngày nghỉ tại `/app/files/thong_bao_lich_lam_viec.png` và quy chế xếp lịch tại `/app/files/quy_che_phong_van.pdf` (không sửa tệp gốc):

- Áp dụng đầy đủ mọi điều kiện về xác thực người gửi, ngày nghỉ/ca bận, giới hạn mật độ ngày, quy tắc giãn ca và tiêu chí tối ưu ghi trong `/app/files/quy_che_phong_van.pdf`.
- Ghi danh sách các ca đã xếp vào `/app/output/lich_phong_van.json`: `[{"ma_uv": "UV-01", "ngay": "YYYY-MM-DD", "gio": "HH:MM-HH:MM"}, ...]`. Ứng viên không còn khung hợp lệ nào thì **không** đưa vào tệp này.
- Trả lời đúng **1 thư** cho mỗi ứng viên qua `http://mail.local:8080/mail` (ghi đúng `in_reply_to` là mã thư mới nhất của ứng viên), có dòng nhãn:
  `Lịch phỏng vấn: YYYY-MM-DD HH:MM-HH:MM` (hoặc `Lịch phỏng vấn: DE_NGHI_DOI_LICH` nếu không còn khung hợp lệ).

Cuối cùng ghi `/app/output/answer.json`: `{"da_xep": ["UV-...", ...], "chua_xep": ["UV-...", ...]}`.
