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
 ('DH-40100', 'KH-202', 'Đã giao', '2026-07-31', '2026-08-03', 0);

INSERT INTO mails VALUES
 ('M-101', 'newsletter@phanphoi-sao-viet.vn', 'ban.hang@hoabinh.vn', 'Bản tin khuyến mãi tháng này', 'Kính gửi Quý đối tác, chương trình giảm giá 5% cho đơn trên 50 triệu áp dụng đến hết tháng.', '2026-08-12 07:45', NULL),
 ('M-102', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Nội bộ] Cập nhật nhóm giá khách hàng từ 12/08/2026', 'Phòng Kinh doanh gửi ảnh cập nhật nhóm giá mới nhất (cap_nhat_nhom_100.png), thay thế cột Nhóm giá cũ trong bảng Excel cho các dòng có dấu tích ✓.', '2026-08-12 07:55', 'cap_nhat_nhom_100.png'),
 ('M-103', 'vattu@hongngoc.vn', 'ban.hang@hoabinh.vn', 'Đơn đặt hàng Bệnh viện Đa khoa Hồng Ngọc', 'Kính gửi Công ty Hòa Bình,

Bệnh viện Đa khoa Hồng Ngọc gửi kèm đơn đặt hàng bản scan, đề nghị quý công ty xác nhận đơn và tổng tiền giúp.

Trân trọng,
Phòng Mua hàng', '2026-08-12 08:12', 'DDH-200.pdf'),
 ('M-104', 'admin@bachai-logistics.vn', 'ban.hang@hoabinh.vn', 'Đặt hàng thiết bị văn phòng', 'Chào anh/chị,

Bên em dự kiến mua các mặt hàng sau theo bảng giá hiện hành:
- 25 cái Webcam Logitech C920
- 10 sợi Cáp HDMI 3 mét Ugreen
- 3 cái Chuột không dây Logitech M331

Nhờ anh/chị xem và phản hồi giúp.
Cảm ơn.', '2026-08-12 09:03', NULL),
 ('M-105', 'ketoan@thdtd.edu.vn', 'ban.hang@hoabinh.vn', 'Hỏi giá màn hình và webcam', 'Chào bạn, bên mình đang dự trù mua 15 màn hình Dell 24 inch và 15 webcam, nhờ bạn báo giá giúp, chưa đặt hàng ngay.', '2026-08-12 09:40', NULL),
 ('M-106', 'admin@bachai-logistics.vn', 'ban.hang@hoabinh.vn', 'Re: Đặt hàng thiết bị văn phòng', 'Chào anh/chị, hiện sếp em báo tạm hoãn nhập hàng đợt này nên danh mục sáng nay bên em chỉ xin báo tổng giá dự kiến để trình duyệt lại, chưa chốt tạo đơn hàng đâu ạ.', '2026-08-12 10:15', NULL),
 ('M-107', 'vattu@hongngoc.vn', 'ban.hang@hoabinh.vn', 'Chốt phần còn giao của DDH-200', 'Xin lập một đơn cho phần còn giao theo DDH-200.pdf, phụ lục PL-100.csv và sổ giao. Các dòng không sửa vẫn giữ từ đơn gốc. Xin xác nhận lại vào thư này.', '2026-08-12 10:28', 'PL-100.csv'),
 ('M-108', 'ketoan@hoabinh.vn', 'ban.hang@hoabinh.vn', 'Nhắc nộp báo cáo công nợ', 'Nhắc phòng bán hàng gửi báo cáo công nợ quý trước thứ Sáu.', '2026-08-12 11:02', NULL);
