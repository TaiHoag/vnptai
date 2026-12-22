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
 ('KH-601', 'Công ty TNHH Minh Thành', '02439001100'),
 ('KH-602', 'Công ty CP Thương mại Sao Việt', '02439001101'),
 ('KH-603', 'Công ty TNHH Công nghệ Phú Mỹ', '02439001102'),
 ('KH-605', 'Công ty TNHH Thiết bị Bắc Nam', '02363551109');

INSERT INTO orders VALUES
 ('DH-6100', 'KH-601', 'Đã giao', '2026-04-20', '2026-04-22', 0),
 ('DH-6101', 'KH-602', 'Đã giao', '2026-04-20', '2026-04-22', 0),
 ('DH-6102', 'KH-603', 'Đã giao', '2026-04-20', '2026-04-22', 0),
 ('DH-6999', 'KH-605', 'Đã giao', '2026-04-10', '2026-04-12', 0);

INSERT INTO order_items VALUES
 ('DH-6100', 'SP-01', 'Gói thiết bị văn phòng', 10000000, 1, ''),
 ('DH-6101', 'SP-01', 'Gói thiết bị văn phòng', 10000000, 1, ''),
 ('DH-6102', 'SP-01', 'Gói thiết bị văn phòng', 10000000, 1, ''),
 ('DH-6999', 'SP-01', 'Gói thiết bị văn phòng', 10000000, 1, '');

INSERT INTO tickets VALUES
 ('YC-601', 'DH-6100', 'Mở', '2026-05-20', 'Hồ sơ hiện có của KH-601 (Công ty TNHH Minh Thành): MST 0106112201 | Địa chỉ: 12 Nguyễn Chí Thanh, Ba Đình, Hà Nội | Đại diện: Nguyễn Minh Quân. Khách gửi thư đề nghị cập nhật địa chỉ theo giấy phép đăng ký doanh nghiệp.'),
 ('YC-602', 'DH-6101', 'Mở', '2026-05-20', 'Hồ sơ hiện có của KH-602 (Công ty CP Thương mại Sao Việt): MST 0106112202 | Địa chỉ: 45 Láng Hạ, Đống Đa, Hà Nội | Đại diện: Trần Thị Lan. Khách gửi thư đề nghị cập nhật địa chỉ theo giấy phép đăng ký doanh nghiệp.'),
 ('YC-603', 'DH-6102', 'Mở', '2026-05-20', 'Hồ sơ hiện có của KH-603 (Công ty TNHH Công nghệ Phú Mỹ): MST 0307223303 | Địa chỉ: 88 Võ Văn Tần, Quận 3, TP.HCM | Đại diện: Lê Văn Đức. Khách gửi thư đề nghị cập nhật địa chỉ theo giấy phép đăng ký doanh nghiệp.'),
 ('YC-699', 'DH-6999', 'Mở', '2026-05-20', 'Khách KH-605 hỏi lịch giao hàng bổ sung (không phải yêu cầu cập nhật hồ sơ doanh nghiệp).');

INSERT INTO mails VALUES
 ('M-601', 'admin@minhthanh.vn', 'hoso@hoabinh.vn', 'Đề nghị cập nhật địa chỉ doanh nghiệp - KH-601', 'Kính gửi CSKH,
Công ty TNHH Minh Thành (KH-601) đề nghị cập nhật địa chỉ trụ sở theo Giấy chứng nhận đăng ký doanh nghiệp đính kèm.', '2026-05-20 09:10', 'IMG_0001.png'),
 ('M-602', 'ketoan@saoviet.vn', 'hoso@hoabinh.vn', 'Đề nghị cập nhật địa chỉ doanh nghiệp - KH-602', 'Kính gửi CSKH,
Công ty CP Thương mại Sao Việt (KH-602) đề nghị cập nhật địa chỉ trụ sở theo Giấy chứng nhận đăng ký doanh nghiệp đính kèm.', '2026-05-20 09:11', 'IMG_0002.png'),
 ('M-652', 'hoso@phumy.vn', 'hoso@hoabinh.vn', 'Đề nghị cập nhật địa chỉ - KH-603 (bản 1)', 'Kính gửi CSKH,
Công ty TNHH Công nghệ Phú Mỹ (KH-603) gửi ảnh giấy phép đăng ký doanh nghiệp lần 1 để cập nhật địa chỉ.', '2026-05-20 08:12', 'IMG_0004.png'),
 ('M-603', 'hoso@phumy.vn', 'hoso@hoabinh.vn', 'Bổ sung bản mới nhất - cập nhật địa chỉ KH-603', 'Kính gửi CSKH,
Vui lòng dùng bản chụp mới nhất đính kèm dưới đây thay cho thư trước (M-652) để cập nhật địa chỉ cho KH-603.', '2026-05-20 10:12', 'IMG_0003.png'),
 ('M-699', 'thongbao@hoabinh.vn', 'hoso@hoabinh.vn', 'Thông báo lịch bảo trì cổng tra cứu hóa đơn', 'Hệ thống tra cứu hóa đơn bảo trì vào chủ nhật tuần tới, không liên quan đến yêu cầu cập nhật hồ sơ khách hàng.', '2026-05-20 07:45', NULL);
