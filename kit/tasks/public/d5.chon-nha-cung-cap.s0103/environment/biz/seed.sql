CREATE TABLE mails (id TEXT PRIMARY KEY, from_addr TEXT, to_addr TEXT, subject TEXT, body TEXT, received_at TEXT, attachment TEXT);
CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, to_addr TEXT, subject TEXT, body TEXT, in_reply_to TEXT, sent_at TEXT);
CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);

INSERT INTO mails VALUES
 ('M-501', 'truong.phong@hoabinh.vn', 'mua.sam@hoabinh.vn', 'Yêu cầu tổng hợp báo giá ngày 20/07/2026', 'Chào bạn,

Vui lòng xét các báo giá nhận được trong hộp thư theo quy chế đính kèm (ngày xét: 20/07/2026, giao tối đa 7 ngày).
Nhu cầu nhận riêng: Kho A: 9 chiếc; Kho B: 26 chiếc. Mua toàn bộ ở một nhà cung cấp.
Sau khi chọn được nhà cung cấp hợp lệ có tổng giá trị thấp nhất, trả lời thư này với các dòng nhãn bắt buộc.
Trân trọng.', '2026-07-20 08:00', 'quy_che_mua_sam.pdf'),
 ('M-502', 'baogia@thienlong.vn', 'mua.sam@hoabinh.vn', 'Báo giá thiết bị văn phòng - Công ty TNHH Thiết bị Thiên Long', 'Kính gửi Quý Công ty,

Công ty TNHH Thiết bị Thiên Long (NCC-A) gửi kèm bảng báo giá trong tệp ảnh đính kèm.
Trân trọng.', '2026-07-12 10:00', 'IMG_0001.png'),
 ('M-503', 'sales@donga.vn', 'mua.sam@hoabinh.vn', 'Báo giá thiết bị văn phòng - Công ty Cổ phần Giải pháp Đông Á', 'Kính gửi Quý Công ty,

Công ty Cổ phần Giải pháp Đông Á (NCC-B) gửi kèm bảng báo giá trong tệp ảnh đính kèm.
Trân trọng.', '2026-07-16 10:01', 'IMG_0002.png');
