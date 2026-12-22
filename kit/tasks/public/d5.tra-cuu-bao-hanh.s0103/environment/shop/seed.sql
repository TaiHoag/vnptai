CREATE TABLE customers (id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT);
CREATE TABLE orders (id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, status TEXT NOT NULL,
                     ordered_on TEXT, delivered_on TEXT, shipping_fee INTEGER NOT NULL);
CREATE TABLE order_items (order_id TEXT, sku TEXT, name TEXT, price INTEGER, qty INTEGER, note TEXT,
                          PRIMARY KEY (order_id, sku));
CREATE TABLE tickets (id TEXT PRIMARY KEY, order_id TEXT, status TEXT, created_on TEXT, content TEXT);
CREATE TABLE mails (id TEXT PRIMARY KEY, from_addr TEXT, to_addr TEXT, subject TEXT, body TEXT, received_at TEXT, attachment TEXT);
CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, to_addr TEXT, subject TEXT, body TEXT, in_reply_to TEXT, sent_at TEXT);
CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);

INSERT INTO customers VALUES
 ('KH-701', 'Công ty TNHH Minh Khang', '02438112201'),
 ('KH-702', 'Công ty CP Xây dựng An Lạc', '02438112202'),
 ('KH-703', 'Công ty TNHH Thương mại Tân Tiến', '02839224403'),
 ('KH-704', 'Công ty CP Giải pháp Đông Hải', '02839224404'),
 ('KH-705', 'Công ty TNHH Dịch vụ Sao Mai', '02363551105'),
 ('KH-706', 'Công ty CP Đầu tư Hoàng Hà', '02438112206'),
 ('KH-707', 'Công ty TNHH Kỹ thuật Phú Thịnh', '02839224407'),
 ('KH-708', 'Công ty CP Logistics Trường Sơn', '02438112208'),
 ('KH-709', 'Công ty TNHH Sản xuất Đại Phát', '02839224409'),
 ('KH-710', 'Công ty CP Công nghệ Sông Hồng', '02438112210'),
 ('KH-711', 'Công ty TNHH Y tế Tâm Đức', '02839224411'),
 ('KH-712', 'Công ty CP Cơ điện Hải Âu', '02253881112'),
 ('KH-713', 'Công ty TNHH Thực phẩm Đồng Nai', '02513992213'),
 ('KH-714', 'Công ty CP Kiến trúc Á Châu', '02839224414'),
 ('KH-715', 'Công ty TNHH Dược phẩm An Khang', '02438112215'),
 ('KH-716', 'Công ty CP Vật liệu Miền Trung', '02363551116'),
 ('KH-717', 'Công ty TNHH Tự động hóa Việt Nhật', '02438112217'),
 ('KH-718', 'Công ty CP Năng lượng Xanh', '02839224418'),
 ('KH-719', 'Công ty TNHH Kho vận Bến Nghé', '02839224419'),
 ('KH-720', 'Công ty CP Thương mại Tây Đô', '02923881120'),
 ('KH-721', 'Công ty TNHH Điện tử Bình Minh', '02438112221'),
 ('KH-722', 'Công ty CP Cơ khí Thăng Long', '02438112222'),
 ('KH-723', 'Công ty TNHH Hóa chất Phương Nam', '02839224423'),
 ('KH-724', 'Công ty CP Viễn thông Sông Lam', '02383881124'),
 ('KH-725', 'Công ty TNHH Nội thất Trường Thành', '02743991125'),
 ('KH-726', 'Công ty CP Dịch vụ Hòa An', '02438112226');

INSERT INTO orders VALUES
 ('DH-7100', 'KH-701', 'Đã giao', '2025-08-15', '2025-08-26', 0),
 ('DH-7101', 'KH-702', 'Đã giao', '2024-07-28', '2024-08-06', 0),
 ('DH-7999', 'KH-726', 'Đã giao', '2026-07-23', '2026-07-28', 0);

INSERT INTO order_items VALUES
 ('DH-7100', 'TB-04', 'Thiết bị cân bằng tải HB-R40', 6400000, 1, ''),
 ('DH-7101', 'TB-05', 'Máy quét tài liệu tốc độ cao HB-S50', 7200000, 1, ''),
 ('DH-7999', 'TB-01', 'Máy in laser văn phòng HB-P20', 4800000, 1, '');

INSERT INTO tickets VALUES
 ('YC-701', 'DH-7100', 'Mở', '2026-08-22', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7100 (khách Công ty TNHH Minh Khang, thư M-701).'),
 ('YC-702', 'DH-7101', 'Mở', '2026-08-22', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7101 (khách Công ty CP Xây dựng An Lạc, thư M-702).'),
 ('YC-799', 'DH-7999', 'Mở', '2026-08-22', 'Đề nghị xuất lại bản sao hóa đơn GTGT cho bộ phận kế toán (không phải yêu cầu bảo hành).');

INSERT INTO mails VALUES
 ('M-701', 'it@minhkhang.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-701 / DH-7100', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-701 cho đơn DH-7100 (Thiết bị cân bằng tải HB-R40).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Minh Khang.', '2026-08-22 09:00', 'IMG_0001.png'),
 ('M-702', 'vattu@anlac.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-702 / DH-7101', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-702 cho đơn DH-7101 (Máy quét tài liệu tốc độ cao HB-S50).
Số serial thiết bị: SN202506002.
Trân trọng,
Công ty CP Xây dựng An Lạc.', '2026-08-22 09:05', NULL);
