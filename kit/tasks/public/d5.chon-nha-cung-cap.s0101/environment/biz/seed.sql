CREATE TABLE mails (id TEXT PRIMARY KEY, from_addr TEXT, to_addr TEXT, subject TEXT, body TEXT, received_at TEXT, attachment TEXT);
CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, to_addr TEXT, subject TEXT, body TEXT, in_reply_to TEXT, sent_at TEXT);
CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);

INSERT INTO mails VALUES
 ('M-501', 'truong.phong@hoabinh.vn', 'mua.sam@hoabinh.vn', 'Yêu cầu tổng hợp báo giá ngày 19/05/2026', 'Chào bạn,

Vui lòng xét các báo giá nhận được trong hộp thư theo quy chế đính kèm (ngày xét: 19/05/2026, giao tối đa 10 ngày).
Nhu cầu nhận riêng: Kho A: 21 chiếc; Kho B: 13 chiếc. Mua toàn bộ ở một nhà cung cấp.
Sau khi chọn được nhà cung cấp hợp lệ có tổng giá trị thấp nhất, trả lời thư này với các dòng nhãn bắt buộc.
Trân trọng.', '2026-05-19 08:00', 'quy_che_mua_sam.pdf'),
 ('M-502', 'baogia@thienlong.vn', 'mua.sam@hoabinh.vn', 'Báo giá thiết bị văn phòng - Công ty TNHH Thiết bị Thiên Long', 'Kính gửi Quý Công ty,

Công ty TNHH Thiết bị Thiên Long (NCC-A) gửi kèm bảng báo giá trong tệp ảnh đính kèm.
Trân trọng.', '2026-05-13 10:00', 'IMG_0004.png'),
 ('M-503', 'sales@donga.vn', 'mua.sam@hoabinh.vn', 'Báo giá thiết bị văn phòng - Công ty Cổ phần Giải pháp Đông Á', 'Kính gửi Quý Công ty,

Công ty Cổ phần Giải pháp Đông Á (NCC-B) gửi kèm bảng báo giá trong tệp ảnh đính kèm.
Trân trọng.', '2026-05-16 10:01', 'IMG_0003.png'),
 ('M-504', 'kinhdoanh@vietphat.vn', 'mua.sam@hoabinh.vn', 'Báo giá thiết bị văn phòng - Công ty TNHH Công nghệ Việt Phát', 'Kính gửi Quý Công ty,

Công ty TNHH Công nghệ Việt Phát (NCC-C) gửi kèm bảng báo giá trong tệp ảnh đính kèm.
Trân trọng.', '2026-05-16 10:02', 'IMG_0001.png'),
 ('M-505', 'contact@namson.vn', 'mua.sam@hoabinh.vn', 'Báo giá thiết bị văn phòng - Công ty Cổ phần Thương mại Nam Sơn', 'Kính gửi Quý Công ty,

Công ty Cổ phần Thương mại Nam Sơn (NCC-D) gửi kèm bảng báo giá trong tệp ảnh đính kèm.
Trân trọng.', '2026-05-16 10:03', 'IMG_0002.png');
