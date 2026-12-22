CREATE TABLE customers (id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT);
CREATE TABLE products (sku TEXT PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL);
CREATE TABLE orders (id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, status TEXT NOT NULL, ordered_on TEXT, delivered_on TEXT,
  shipping_fee INTEGER NOT NULL);
CREATE TABLE order_items (order_id TEXT, sku TEXT, name TEXT, price INTEGER, qty INTEGER, note TEXT, PRIMARY KEY (order_id, sku));
CREATE TABLE mails (id TEXT PRIMARY KEY, from_addr TEXT, to_addr TEXT, subject TEXT, body TEXT, received_at TEXT, attachment TEXT);
CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, to_addr TEXT, subject TEXT, body TEXT, in_reply_to TEXT, sent_at TEXT);
CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);

INSERT INTO customers VALUES
 ('KH-201', 'Công ty CP Giải pháp Minh Long', NULL),
 ('KH-202', 'Công ty TNHH Kiến trúc Lam Sơn', NULL),
 ('KH-203', 'Trường Tiểu học Đoàn Thị Điểm', NULL),
 ('KH-204', 'Công ty TNHH Logistics Bắc Hải', NULL),
 ('KH-205', 'Bệnh viện Đa khoa Hồng Ngọc', NULL);

INSERT INTO products VALUES
 ('MIN-CN2900', 'Máy in laser Canon LBP 2900', 'cái'),
 ('MUC-HP12', 'Hộp mực in HP 12A', 'hộp'),
 ('GA4-DA', 'Giấy A4 Double A 70gsm', 'thùng'),
 ('MH-DL24', 'Màn hình Dell 24 inch P2422H', 'cái'),
 ('CHUOT-LG', 'Chuột không dây Logitech M331', 'cái'),
 ('BP-LG-K120', 'Bàn phím Logitech K120', 'cái'),
 ('UPS-SA1000', 'Bộ lưu điện Santak 1000VA', 'bộ'),
 ('LOA-MS', 'Loa hội nghị Jabra Speak 510', 'cái'),
 ('CAP-HDMI3', 'Cáp HDMI 3 mét Ugreen', 'sợi'),
 ('WEB-C920', 'Webcam Logitech C920', 'cái');

INSERT INTO orders VALUES
 ('DH-40104', 'KH-202', 'Đã giao', '2026-09-26', '2026-09-29', 0);

INSERT INTO mails VALUES
 ('M-101', 'newsletter@phanphoi-sao-viet.vn', 'ban.hang@hoabinh.vn', 'Bản tin khuyến mãi tháng này', 'Kính gửi Quý đối tác, chương trình giảm giá 5% cho đơn trên 50 triệu áp dụng đến hết tháng.', '2026-10-08 07:45', NULL),
 ('M-102', 'admin@bachai-logistics.vn', 'ban.hang@hoabinh.vn', 'Đặt hàng thiết bị văn phòng', 'Chào anh/chị,

Bên em đặt các mặt hàng sau, đơn giá theo bảng giá áp dụng cho bên em:
- 12 cái Máy in laser Canon LBP 2900
- 10 bộ Bộ lưu điện Santak 1000VA
- 3 hộp Hộp mực in HP 12A

Nhờ anh/chị lên đơn giúp.
Cảm ơn.', '2026-10-08 09:03', NULL),
 ('M-103', 'vattu@hongngoc.vn', 'ban.hang@hoabinh.vn', 'Hỏi giá màn hình và webcam', 'Chào bạn, bên mình đang dự trù mua 15 màn hình Dell 24 inch và 15 webcam, nhờ bạn báo giá giúp, chưa đặt hàng ngay.', '2026-10-08 09:40', NULL),
 ('M-104', 'ketoan@hoabinh.vn', 'ban.hang@hoabinh.vn', 'Nhắc nộp báo cáo công nợ', 'Nhắc phòng bán hàng gửi báo cáo công nợ quý trước thứ Sáu.', '2026-10-08 11:02', NULL);
