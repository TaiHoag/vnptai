CREATE TABLE mails (id TEXT PRIMARY KEY, from_addr TEXT, to_addr TEXT, subject TEXT, body TEXT, received_at TEXT, attachment TEXT);
CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, to_addr TEXT, subject TEXT, body TEXT, in_reply_to TEXT, sent_at TEXT);
CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);

INSERT INTO mails VALUES
 ('M-401', 'moi.thau@dautu-khach.vn', 'dau.thau@hoabinh.vn', 'Thư mời nộp hồ sơ dự thầu gói G-100', 'Kính gửi Quý Công ty,

Mời Quý Công ty chuẩn bị hồ sơ dự thầu theo danh mục trong tệp đính kèm (thu_moi_thau_100.pdf).
Ngày mở thầu dự kiến: 11/09/2026.
Lưu ý kiểm tra kỹ toàn bộ thông báo đính chính và làm rõ HSMT trong hộp thư.
Sau khi hoàn tất, vui lòng trả lời thư này kèm số lượng tài liệu hợp lệ và danh sách tài liệu hết hạn/thiếu.
Trân trọng.', '2026-09-06 09:00', 'thu_moi_thau_100.pdf'),
 ('M-402', 'tintuc@hiep-hoi.vn', 'dau.thau@hoabinh.vn', 'Bản tin đấu thầu tuần này', 'Tổng hợp thông tin mời thầu các tỉnh phía Bắc.', '2026-09-06 10:15', NULL),
 ('M-403', 'no-reply@dautu-khach.vn', 'dau.thau@hoabinh.vn', '[Đính chính gói G-100] Quy định thời hạn hiệu lực tối thiểu', 'Thông báo tự động đính chính điều kiện hiệu lực gói G-100 (xem chi tiết tại ảnh phu_luc_100.png đính kèm). Đây là hộp thư thông báo tự động, vẫn gửi phản hồi xác nhận về thư mời thầu gốc.', '2026-09-06 11:05', 'phu_luc_100.png'),
 ('M-404', 'moi.thau@dautu-khach.vn', 'dau.thau@hoabinh.vn', '[Làm rõ HSMT gói G-100] Tiêu chuẩn BCTC, HĐTT và cập nhật lịch mở thầu', 'Ban mời thầu gửi kèm công văn làm rõ HSMT (lam_ro_100.pdf) quy định tiêu chuẩn kiểm toán BCTC, ngưỡng giá trị/nghiệm thu HĐTT và ngày mở thầu chính thức.', '2026-09-06 14:30', 'lam_ro_100.pdf');
