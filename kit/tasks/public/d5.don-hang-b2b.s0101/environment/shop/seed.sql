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
 ('DH-40101', 'KH-205', 'Đã giao', '2026-08-04', '2026-08-07', 0);

INSERT INTO mails VALUES
 ('M-101', 'newsletter@phanphoi-sao-viet.vn', 'ban.hang@hoabinh.vn', 'Bản tin khuyến mãi tháng này', 'Kính gửi Quý đối tác, chương trình giảm giá 5% cho đơn trên 50 triệu áp dụng đến hết tháng.', '2026-08-16 07:45', NULL),
 ('M-102', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Nội bộ] Cập nhật nhóm giá khách hàng từ 16/08/2026', 'Phòng Kinh doanh gửi ảnh cập nhật nhóm giá mới nhất (cap_nhat_nhom_101.png), thay thế cột Nhóm giá cũ trong bảng Excel cho các dòng có dấu tích ✓.', '2026-08-16 07:55', 'cap_nhat_nhom_101.png'),
 ('M-103', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Nội bộ] Xác nhận nhóm giá KH-201', 'Xác nhận nhóm giá áp dụng cho KH-201 tại ảnh đính kèm (xac_nhan_nhom_101.png, dòng đánh dấu ✓).', '2026-08-16 07:58', 'xac_nhan_nhom_101.png'),
 ('M-104', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #01', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_01.pdf, đọc đủ 4 trang).', '2026-08-16 08:04', 'tl_gia_101_01.pdf'),
 ('M-105', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #02', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_02.pdf, đọc đủ 4 trang).', '2026-08-16 08:05', 'tl_gia_101_02.pdf'),
 ('M-106', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #03', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_03.pdf, đọc đủ 4 trang).', '2026-08-16 08:06', 'tl_gia_101_03.pdf'),
 ('M-107', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #04', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_04.pdf, đọc đủ 4 trang).', '2026-08-16 08:07', 'tl_gia_101_04.pdf'),
 ('M-108', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #05', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_05.pdf, đọc đủ 4 trang).', '2026-08-16 08:08', 'tl_gia_101_05.pdf'),
 ('M-109', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #06', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_06.pdf, đọc đủ 4 trang).', '2026-08-16 08:09', 'tl_gia_101_06.pdf'),
 ('M-110', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #07', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_07.pdf, đọc đủ 4 trang).', '2026-08-16 08:10', 'tl_gia_101_07.pdf'),
 ('M-111', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #08', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_08.pdf, đọc đủ 4 trang).', '2026-08-16 08:11', 'tl_gia_101_08.pdf'),
 ('M-112', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #09', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_09.pdf, đọc đủ 4 trang).', '2026-08-16 08:12', 'tl_gia_101_09.pdf'),
 ('M-113', 'kinh.doanh@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Bảng giá] Phụ lục đơn giá #10', 'Phòng Kinh doanh gửi tệp đối chiếu giá (tl_gia_101_10.pdf, đọc đủ 4 trang).', '2026-08-16 08:13', 'tl_gia_101_10.pdf'),
 ('M-114', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #01', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_01.pdf, đọc đủ 4 trang).', '2026-08-16 08:16', 'tl_kho_101_01.pdf'),
 ('M-115', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #02', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_02.pdf, đọc đủ 4 trang).', '2026-08-16 08:17', 'tl_kho_101_02.pdf'),
 ('M-116', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #03', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_03.pdf, đọc đủ 4 trang).', '2026-08-16 08:18', 'tl_kho_101_03.pdf'),
 ('M-117', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #04', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_04.pdf, đọc đủ 4 trang).', '2026-08-16 08:19', 'tl_kho_101_04.pdf'),
 ('M-118', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #05', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_05.pdf, đọc đủ 4 trang).', '2026-08-16 08:20', 'tl_kho_101_05.pdf'),
 ('M-119', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #06', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_06.pdf, đọc đủ 4 trang).', '2026-08-16 08:21', 'tl_kho_101_06.pdf'),
 ('M-120', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #07', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_07.pdf, đọc đủ 4 trang).', '2026-08-16 08:22', 'tl_kho_101_07.pdf'),
 ('M-121', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #08', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_08.pdf, đọc đủ 4 trang).', '2026-08-16 08:23', 'tl_kho_101_08.pdf'),
 ('M-122', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #09', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_09.pdf, đọc đủ 4 trang).', '2026-08-16 08:24', 'tl_kho_101_09.pdf'),
 ('M-123', 'kho@hoabinh.vn', 'ban.hang@hoabinh.vn', '[Kho] Phiếu kiểm tra tồn xuất #10', 'Kho gửi xác nhận khả dụng mặt hàng (tl_kho_101_10.pdf, đọc đủ 4 trang).', '2026-08-16 08:25', 'tl_kho_101_10.pdf'),
 ('M-124', 'admin@bachai-logistics.vn', 'ban.hang@hoabinh.vn', 'Đơn đặt hàng Công ty TNHH Logistics Bắc Hải', 'Kính gửi Công ty Hòa Bình,

Công ty TNHH Logistics Bắc Hải gửi kèm đơn đặt hàng bản scan, đề nghị quý công ty xác nhận đơn và tổng tiền giúp.

Trân trọng,
Phòng Mua hàng', '2026-08-16 08:12', 'DDH-201.pdf'),
 ('M-125', 'ketoan@thdtd.edu.vn', 'ban.hang@hoabinh.vn', 'Đặt hàng thiết bị văn phòng', 'Chào anh/chị,

Bên em dự kiến mua các mặt hàng sau theo bảng giá hiện hành:
- 12 bộ Bộ lưu điện Santak 1000VA
- 25 cái Màn hình Dell 24 inch P2422H
- 12 hộp Hộp mực in HP 12A

Nhờ anh/chị xem và phản hồi giúp.
Cảm ơn.', '2026-08-16 09:03', NULL),
 ('M-126', 'vanphong@lamson.com.vn', 'ban.hang@hoabinh.vn', 'Hỏi giá màn hình và webcam', 'Chào bạn, bên mình đang dự trù mua 15 màn hình Dell 24 inch và 15 webcam, nhờ bạn báo giá giúp, chưa đặt hàng ngay.', '2026-08-16 09:40', NULL),
 ('M-127', 'admin@bachai-logistics.vn', 'ban.hang@hoabinh.vn', 'Chốt phần còn giao của DDH-201', 'Xin lập một đơn cho phần còn giao theo DDH-201.pdf, phụ lục PL-101.csv và sổ giao. Các dòng không sửa vẫn giữ từ đơn gốc. Xin xác nhận lại vào thư này.', '2026-08-16 10:28', 'PL-101.csv'),
 ('M-128', 'mua.hang@minhlong.vn', 'ban.hang@hoabinh.vn', 'Đặt bổ sung vật tư - Công ty CP Giải pháp Minh Long', 'Chào phòng Kinh doanh,

Nhờ anh/chị lên đơn giúp cho bên em theo đơn đặt hàng scan đính kèm (DDH-B-201.pdf) và báo tổng tiền xác nhận giúp ạ.', '2026-08-16 10:35', 'DDH-B-201.pdf'),
 ('M-129', 'ketoan@hoabinh.vn', 'ban.hang@hoabinh.vn', 'Nhắc nộp báo cáo công nợ', 'Nhắc phòng bán hàng gửi báo cáo công nợ quý trước thứ Sáu.', '2026-08-16 11:02', NULL);
