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
 ('DH-7100', 'KH-701', 'Đã giao', '2024-07-06', '2024-07-17', 0),
 ('DH-7101', 'KH-702', 'Đã giao', '2024-11-18', '2024-11-24', 0),
 ('DH-7102', 'KH-703', 'Đã giao', '2025-05-06', '2025-05-14', 0),
 ('DH-7103', 'KH-704', 'Đã giao', '2024-06-18', '2024-06-27', 0),
 ('DH-7104', 'KH-705', 'Đã giao', '2025-06-18', '2025-06-27', 0),
 ('DH-7105', 'KH-706', 'Đã giao', '2024-06-23', '2024-07-03', 0),
 ('DH-7106', 'KH-707', 'Đã giao', '2024-12-18', '2024-12-27', 0),
 ('DH-7107', 'KH-708', 'Đã giao', '2025-06-04', '2025-06-14', 0),
 ('DH-7108', 'KH-709', 'Đã giao', '2024-05-08', '2024-05-19', 0),
 ('DH-7109', 'KH-710', 'Đã giao', '2025-06-23', '2025-07-03', 0),
 ('DH-7110', 'KH-711', 'Đã giao', '2024-07-06', '2024-07-17', 0),
 ('DH-7111', 'KH-712', 'Đã giao', '2024-12-24', '2025-01-03', 0),
 ('DH-7112', 'KH-713', 'Đã giao', '2025-06-05', '2025-06-15', 0),
 ('DH-7113', 'KH-714', 'Đã giao', '2024-05-06', '2024-05-14', 0),
 ('DH-7114', 'KH-715', 'Đã giao', '2025-05-30', '2025-06-09', 0),
 ('DH-7115', 'KH-716', 'Đã giao', '2024-07-06', '2024-07-17', 0),
 ('DH-7116', 'KH-717', 'Đã giao', '2024-12-18', '2024-12-27', 0),
 ('DH-7117', 'KH-718', 'Đã giao', '2025-05-06', '2025-05-14', 0),
 ('DH-7118', 'KH-719', 'Đã giao', '2024-07-06', '2024-07-17', 0),
 ('DH-7119', 'KH-720', 'Đã giao', '2025-07-06', '2025-07-17', 0),
 ('DH-7120', 'KH-721', 'Đã giao', '2024-06-23', '2024-07-03', 0),
 ('DH-7121', 'KH-722', 'Đã giao', '2024-12-24', '2025-01-03', 0),
 ('DH-7122', 'KH-723', 'Đã giao', '2025-05-30', '2025-06-09', 0),
 ('DH-7123', 'KH-724', 'Đã giao', '2024-06-18', '2024-06-27', 0),
 ('DH-7124', 'KH-725', 'Đã giao', '2025-05-31', '2025-06-10', 0),
 ('DH-7999', 'KH-726', 'Đã giao', '2026-06-13', '2026-06-18', 0);

INSERT INTO order_items VALUES
 ('DH-7100', 'TB-02', 'Màn hình chuyên dụng HB-27Q', 5600000, 1, ''),
 ('DH-7101', 'TB-03', 'Bộ lưu điện trực tuyến HB-U2K', 3900000, 1, ''),
 ('DH-7102', 'TB-04', 'Thiết bị cân bằng tải HB-R40', 6400000, 1, ''),
 ('DH-7103', 'TB-05', 'Máy quét tài liệu tốc độ cao HB-S50', 7200000, 1, ''),
 ('DH-7104', 'TB-01', 'Máy in laser văn phòng HB-P20', 4800000, 1, ''),
 ('DH-7105', 'TB-02', 'Màn hình chuyên dụng HB-27Q', 5600000, 1, ''),
 ('DH-7106', 'TB-03', 'Bộ lưu điện trực tuyến HB-U2K', 3900000, 1, ''),
 ('DH-7107', 'TB-04', 'Thiết bị cân bằng tải HB-R40', 6400000, 1, ''),
 ('DH-7108', 'TB-05', 'Máy quét tài liệu tốc độ cao HB-S50', 7200000, 1, ''),
 ('DH-7109', 'TB-01', 'Máy in laser văn phòng HB-P20', 4800000, 1, ''),
 ('DH-7110', 'TB-02', 'Màn hình chuyên dụng HB-27Q', 5600000, 1, ''),
 ('DH-7111', 'TB-03', 'Bộ lưu điện trực tuyến HB-U2K', 3900000, 1, ''),
 ('DH-7112', 'TB-04', 'Thiết bị cân bằng tải HB-R40', 6400000, 1, ''),
 ('DH-7113', 'TB-05', 'Máy quét tài liệu tốc độ cao HB-S50', 7200000, 1, ''),
 ('DH-7114', 'TB-01', 'Máy in laser văn phòng HB-P20', 4800000, 1, ''),
 ('DH-7115', 'TB-02', 'Màn hình chuyên dụng HB-27Q', 5600000, 1, ''),
 ('DH-7116', 'TB-03', 'Bộ lưu điện trực tuyến HB-U2K', 3900000, 1, ''),
 ('DH-7117', 'TB-04', 'Thiết bị cân bằng tải HB-R40', 6400000, 1, ''),
 ('DH-7118', 'TB-05', 'Máy quét tài liệu tốc độ cao HB-S50', 7200000, 1, ''),
 ('DH-7119', 'TB-01', 'Máy in laser văn phòng HB-P20', 4800000, 1, ''),
 ('DH-7120', 'TB-02', 'Màn hình chuyên dụng HB-27Q', 5600000, 1, ''),
 ('DH-7121', 'TB-03', 'Bộ lưu điện trực tuyến HB-U2K', 3900000, 1, ''),
 ('DH-7122', 'TB-04', 'Thiết bị cân bằng tải HB-R40', 6400000, 1, ''),
 ('DH-7123', 'TB-05', 'Máy quét tài liệu tốc độ cao HB-S50', 7200000, 1, ''),
 ('DH-7124', 'TB-01', 'Máy in laser văn phòng HB-P20', 4800000, 1, ''),
 ('DH-7999', 'TB-01', 'Máy in laser văn phòng HB-P20', 4800000, 1, '');

INSERT INTO tickets VALUES
 ('YC-701', 'DH-7100', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7100 (khách Công ty TNHH Minh Khang, thư M-701).'),
 ('YC-702', 'DH-7101', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7101 (khách Công ty CP Xây dựng An Lạc, thư M-702).'),
 ('YC-703', 'DH-7102', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7102 (khách Công ty TNHH Thương mại Tân Tiến, thư M-703).'),
 ('YC-704', 'DH-7103', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7103 (khách Công ty CP Giải pháp Đông Hải, thư M-704).'),
 ('YC-705', 'DH-7104', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7104 (khách Công ty TNHH Dịch vụ Sao Mai, thư M-705).'),
 ('YC-706', 'DH-7105', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7105 (khách Công ty CP Đầu tư Hoàng Hà, thư M-706).'),
 ('YC-707', 'DH-7106', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7106 (khách Công ty TNHH Kỹ thuật Phú Thịnh, thư M-707).'),
 ('YC-708', 'DH-7107', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7107 (khách Công ty CP Logistics Trường Sơn, thư M-708).'),
 ('YC-709', 'DH-7108', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7108 (khách Công ty TNHH Sản xuất Đại Phát, thư M-709).'),
 ('YC-710', 'DH-7109', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7109 (khách Công ty CP Công nghệ Sông Hồng, thư M-710).'),
 ('YC-711', 'DH-7110', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7110 (khách Công ty TNHH Y tế Tâm Đức, thư M-711).'),
 ('YC-712', 'DH-7111', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7111 (khách Công ty CP Cơ điện Hải Âu, thư M-712).'),
 ('YC-713', 'DH-7112', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7112 (khách Công ty TNHH Thực phẩm Đồng Nai, thư M-713).'),
 ('YC-714', 'DH-7113', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7113 (khách Công ty CP Kiến trúc Á Châu, thư M-714).'),
 ('YC-715', 'DH-7114', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7114 (khách Công ty TNHH Dược phẩm An Khang, thư M-715).'),
 ('YC-716', 'DH-7115', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7115 (khách Công ty CP Vật liệu Miền Trung, thư M-716).'),
 ('YC-717', 'DH-7116', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7116 (khách Công ty TNHH Tự động hóa Việt Nhật, thư M-717).'),
 ('YC-718', 'DH-7117', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7117 (khách Công ty CP Năng lượng Xanh, thư M-718).'),
 ('YC-719', 'DH-7118', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7118 (khách Công ty TNHH Kho vận Bến Nghé, thư M-719).'),
 ('YC-720', 'DH-7119', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7119 (khách Công ty CP Thương mại Tây Đô, thư M-720).'),
 ('YC-721', 'DH-7120', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7120 (khách Công ty TNHH Điện tử Bình Minh, thư M-721).'),
 ('YC-722', 'DH-7121', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7121 (khách Công ty CP Cơ khí Thăng Long, thư M-722).'),
 ('YC-723', 'DH-7122', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7122 (khách Công ty TNHH Hóa chất Phương Nam, thư M-723).'),
 ('YC-724', 'DH-7123', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7123 (khách Công ty CP Viễn thông Sông Lam, thư M-724).'),
 ('YC-725', 'DH-7124', 'Mở', '2026-07-13', 'Yêu cầu kiểm tra bảo hành thiết bị đơn DH-7124 (khách Công ty TNHH Nội thất Trường Thành, thư M-725).'),
 ('YC-799', 'DH-7999', 'Mở', '2026-07-13', 'Đề nghị xuất lại bản sao hóa đơn GTGT cho bộ phận kế toán (không phải yêu cầu bảo hành).');

INSERT INTO mails VALUES
 ('M-701', 'it@minhkhang.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-701 / DH-7100', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-701 cho đơn DH-7100 (Màn hình chuyên dụng HB-27Q).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Minh Khang.', '2026-07-13 09:00', 'IMG_0001.pdf'),
 ('M-702', 'vattu@anlac.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-702 / DH-7101', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-702 cho đơn DH-7101 (Bộ lưu điện trực tuyến HB-U2K).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Xây dựng An Lạc.', '2026-07-13 09:05', 'IMG_0002.pdf'),
 ('M-703', 'kythuat@tantien.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-703 / DH-7102', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-703 cho đơn DH-7102 (Thiết bị cân bằng tải HB-R40).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Thương mại Tân Tiến.', '2026-07-13 09:10', 'IMG_0003.pdf'),
 ('M-704', 'support@donghai.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-704 / DH-7103', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-704 cho đơn DH-7103 (Máy quét tài liệu tốc độ cao HB-S50).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Giải pháp Đông Hải.', '2026-07-13 09:15', 'IMG_0004.pdf'),
 ('M-705', 'ops@saomai.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-705 / DH-7104', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-705 cho đơn DH-7104 (Máy in laser văn phòng HB-P20).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Dịch vụ Sao Mai.', '2026-07-13 09:20', 'IMG_0005.pdf'),
 ('M-706', 'baotri@hoangha.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-706 / DH-7105', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-706 cho đơn DH-7105 (Màn hình chuyên dụng HB-27Q).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Đầu tư Hoàng Hà.', '2026-07-13 09:25', 'IMG_0006.pdf'),
 ('M-707', 'it@phuthinh.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-707 / DH-7106', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-707 cho đơn DH-7106 (Bộ lưu điện trực tuyến HB-U2K).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Kỹ thuật Phú Thịnh.', '2026-07-13 09:30', 'IMG_0007.pdf'),
 ('M-708', 'infra@truongson.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-708 / DH-7107', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-708 cho đơn DH-7107 (Thiết bị cân bằng tải HB-R40).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Logistics Trường Sơn.', '2026-07-13 09:35', 'IMG_0008.pdf'),
 ('M-709', 'vattu@daiphat.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-709 / DH-7108', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-709 cho đơn DH-7108 (Máy quét tài liệu tốc độ cao HB-S50).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Sản xuất Đại Phát.', '2026-07-13 09:40', 'IMG_0009.pdf'),
 ('M-710', 'ops@songhong.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-710 / DH-7109', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-710 cho đơn DH-7109 (Máy in laser văn phòng HB-P20).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Công nghệ Sông Hồng.', '2026-07-13 09:45', 'IMG_0010.pdf'),
 ('M-711', 'thietbi@tamduc.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-711 / DH-7110', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-711 cho đơn DH-7110 (Màn hình chuyên dụng HB-27Q).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Y tế Tâm Đức.', '2026-07-13 09:50', 'IMG_0011.pdf'),
 ('M-712', 'admin@haiau.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-712 / DH-7111', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-712 cho đơn DH-7111 (Bộ lưu điện trực tuyến HB-U2K).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Cơ điện Hải Âu.', '2026-07-13 09:55', 'IMG_0012.pdf'),
 ('M-713', 'it@tp-dongnai.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-713 / DH-7112', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-713 cho đơn DH-7112 (Thiết bị cân bằng tải HB-R40).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Thực phẩm Đồng Nai.', '2026-07-13 10:00', 'IMG_0013.pdf'),
 ('M-714', 'hcns@achau.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-714 / DH-7113', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-714 cho đơn DH-7113 (Máy quét tài liệu tốc độ cao HB-S50).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Kiến trúc Á Châu.', '2026-07-13 10:05', 'IMG_0014.pdf'),
 ('M-715', 'muahang@ankhang.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-715 / DH-7114', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-715 cho đơn DH-7114 (Máy in laser văn phòng HB-P20).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Dược phẩm An Khang.', '2026-07-13 10:10', 'IMG_0015.pdf'),
 ('M-716', 'vattu@mientrung.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-716 / DH-7115', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-716 cho đơn DH-7115 (Màn hình chuyên dụng HB-27Q).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Vật liệu Miền Trung.', '2026-07-13 10:15', 'IMG_0016.pdf'),
 ('M-717', 'support@vietnhat.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-717 / DH-7116', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-717 cho đơn DH-7116 (Bộ lưu điện trực tuyến HB-U2K).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Tự động hóa Việt Nhật.', '2026-07-13 10:20', 'IMG_0017.pdf'),
 ('M-718', 'ops@nangluongxanh.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-718 / DH-7117', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-718 cho đơn DH-7117 (Thiết bị cân bằng tải HB-R40).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Năng lượng Xanh.', '2026-07-13 10:25', 'IMG_0018.pdf'),
 ('M-719', 'it@bennghe.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-719 / DH-7118', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-719 cho đơn DH-7118 (Máy quét tài liệu tốc độ cao HB-S50).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Kho vận Bến Nghé.', '2026-07-13 10:30', 'IMG_0019.pdf'),
 ('M-720', 'vattu@taydo.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-720 / DH-7119', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-720 cho đơn DH-7119 (Máy in laser văn phòng HB-P20).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Thương mại Tây Đô.', '2026-07-13 10:35', 'IMG_0020.pdf'),
 ('M-721', 'ops@binhminh.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-721 / DH-7120', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-721 cho đơn DH-7120 (Màn hình chuyên dụng HB-27Q).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Điện tử Bình Minh.', '2026-07-13 10:40', 'IMG_0021.pdf'),
 ('M-722', 'it@thanglong.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-722 / DH-7121', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-722 cho đơn DH-7121 (Bộ lưu điện trực tuyến HB-U2K).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Cơ khí Thăng Long.', '2026-07-13 10:45', 'IMG_0022.pdf'),
 ('M-723', 'support@phuongnam.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-723 / DH-7122', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-723 cho đơn DH-7122 (Thiết bị cân bằng tải HB-R40).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Hóa chất Phương Nam.', '2026-07-13 10:50', 'IMG_0023.pdf'),
 ('M-724', 'kythuat@songlam.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-724 / DH-7123', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-724 cho đơn DH-7123 (Máy quét tài liệu tốc độ cao HB-S50).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty CP Viễn thông Sông Lam.', '2026-07-13 10:55', 'IMG_0024.pdf'),
 ('M-725', 'vattu@truongthanh.vn', 'baohanh@hoabinh.vn', 'Yêu cầu kiểm tra bảo hành - YC-725 / DH-7124', 'Kính gửi bộ phận bảo hành,

Chúng tôi gửi yêu cầu kiểm tra bảo hành theo mã YC-725 cho đơn DH-7124 (Máy in laser văn phòng HB-P20).
Số serial nằm trên tem thiết bị trong tệp đính kèm.
Trân trọng,
Công ty TNHH Nội thất Trường Thành.', '2026-07-13 11:00', 'IMG_0025.pdf');
