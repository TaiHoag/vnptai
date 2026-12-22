CREATE TABLE warehouses (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE products (sku TEXT PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL);
CREATE TABLE stock (warehouse_id TEXT, sku TEXT, qty INTEGER NOT NULL, PRIMARY KEY (warehouse_id, sku));
CREATE TABLE stock_slips (id TEXT PRIMARY KEY, kind TEXT NOT NULL, warehouse_id TEXT NOT NULL, order_id TEXT, ref_slip TEXT,
  slip_date TEXT NOT NULL, note TEXT);
CREATE TABLE stock_slip_items (slip_id TEXT, sku TEXT, qty INTEGER NOT NULL, PRIMARY KEY (slip_id, sku));
CREATE TABLE payment_vouchers (id TEXT PRIMARY KEY, dept TEXT, requester TEXT, amount INTEGER, purpose TEXT,
  stamp_img TEXT, status TEXT, reason_code TEXT);
CREATE TABLE mails (id TEXT PRIMARY KEY, from_addr TEXT, to_addr TEXT, subject TEXT, body TEXT, received_at TEXT, attachment TEXT);
CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, to_addr TEXT, subject TEXT, body TEXT, in_reply_to TEXT, sent_at TEXT);
CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);

INSERT INTO warehouses VALUES ('KHO-HN', 'Kho tổng Hà Nội');

INSERT INTO products VALUES
 ('VT-01', 'Bộ chuyển mạch 24 cổng', 'chiếc'),
 ('VT-02', 'Ổ cứng doanh nghiệp 4TB', 'chiếc'),
 ('VT-03', 'Bộ nguồn dự phòng 2000VA', 'bộ'),
 ('VT-04', 'Cáp quang đơn mốt cuộn 500m', 'cuộn'),
 ('VT-05', 'Màn hình kiểm soát 27 inch', 'chiếc'),
 ('VT-06', 'Tủ rack mạng 42U tiêu chuẩn', 'tủ'),
 ('VT-07', 'Điểm phát Wi-Fi doanh nghiệp', 'bộ'),
 ('VT-08', 'Card quang 10G SFP+', 'chiếc');

INSERT INTO stock VALUES
 ('KHO-HN', 'VT-01', 50),
 ('KHO-HN', 'VT-02', 50),
 ('KHO-HN', 'VT-03', 50),
 ('KHO-HN', 'VT-04', 50),
 ('KHO-HN', 'VT-05', 50),
 ('KHO-HN', 'VT-06', 50),
 ('KHO-HN', 'VT-07', 50),
 ('KHO-HN', 'VT-08', 50);

INSERT INTO stock_slips VALUES
 ('NK-0001', 'Nhập kho', 'KHO-HN', 'PO-2100', NULL, '2026-08-19', 'Nhập hàng theo PO-2100 từ Công ty TNHH Thiết bị Thiên Long'),
 ('NK-0002', 'Nhập kho', 'KHO-HN', 'PO-2101', NULL, '2026-08-18', 'Nhập hàng theo PO-2101 từ Công ty CP Giải pháp Đông Á'),
 ('XT-0001', 'Xuất trả', 'KHO-HN', 'PO-2101', 'NK-0002', '2026-08-19', 'Xuất trả hàng lỗi theo NK-0002 (PO-2101) cho Công ty CP Giải pháp Đông Á'),
 ('NK-0003', 'Nhập kho', 'KHO-HN', 'PO-2101', NULL, '2026-08-20', 'Nhập hàng theo PO-2101 từ Công ty CP Giải pháp Đông Á'),
 ('NK-0004', 'Nhập kho', 'KHO-HN', 'PO-2102', NULL, '2026-08-19', 'Nhập hàng theo PO-2102 từ Công ty TNHH Công nghệ Việt Phát'),
 ('NK-0005', 'Nhập kho', 'KHO-HN', 'PO-2103', NULL, '2026-08-19', 'Nhập hàng theo PO-2103 từ Công ty CP Vật tư Nam Sơn'),
 ('NK-0006', 'Nhập kho', 'KHO-HN', 'PO-2104', NULL, '2026-08-19', 'Nhập hàng theo PO-2104 từ Công ty TNHH Hạ tầng Minh Tâm'),
 ('XT-0002', 'Xuất trả', 'KHO-HN', 'PO-2104', 'NK-0006', '2026-08-20', 'Xuất trả hàng lỗi theo NK-0006 (PO-2104) cho Công ty TNHH Hạ tầng Minh Tâm'),
 ('NK-0007', 'Nhập kho', 'KHO-HN', 'PO-2105', NULL, '2026-08-19', 'Nhập hàng theo PO-2105 từ Công ty CP Viễn thông Đại Dương'),
 ('NK-0008', 'Nhập kho', 'KHO-HN', 'PO-2106', NULL, '2026-08-18', 'Nhập hàng theo PO-2106 từ Công ty TNHH Thiết bị Trường An'),
 ('XT-0003', 'Xuất trả', 'KHO-HN', 'PO-2106', 'NK-0008', '2026-08-19', 'Xuất trả hàng lỗi theo NK-0008 (PO-2106) cho Công ty TNHH Thiết bị Trường An'),
 ('NK-0009', 'Nhập kho', 'KHO-HN', 'PO-2106', NULL, '2026-08-20', 'Nhập hàng theo PO-2106 từ Công ty TNHH Thiết bị Trường An'),
 ('NK-0010', 'Nhập kho', 'KHO-HN', 'PO-2107', NULL, '2026-08-19', 'Nhập hàng theo PO-2107 từ Công ty CP Công nghệ Bắc Hà');

INSERT INTO stock_slip_items VALUES
 ('NK-0001', 'VT-06', 10),
 ('NK-0002', 'VT-07', 9),
 ('XT-0001', 'VT-07', 2),
 ('NK-0003', 'VT-07', 7),
 ('NK-0004', 'VT-08', 8),
 ('NK-0005', 'VT-01', 6),
 ('NK-0006', 'VT-02', 6),
 ('XT-0002', 'VT-02', 2),
 ('NK-0007', 'VT-03', 12),
 ('NK-0008', 'VT-04', 7),
 ('XT-0003', 'VT-04', 2),
 ('NK-0009', 'VT-04', 5),
 ('NK-0010', 'VT-05', 14);

INSERT INTO payment_vouchers VALUES
 ('PC-2100', 'Phòng Mua sắm', 'Lê Thu Hà', 77290000, 'Thanh toán PO-2100 theo hóa đơn 0000801 (Công ty TNHH Thiết bị Thiên Long)', NULL, 'Chờ duyệt', NULL),
 ('PC-2101', 'Phòng Mua sắm', 'Lê Thu Hà', 32200000, 'Thanh toán PO-2101 theo hóa đơn 0000802 (Công ty CP Giải pháp Đông Á)', NULL, 'Chờ duyệt', NULL),
 ('PC-2102', 'Phòng Mua sắm', 'Lê Thu Hà', 11640000, 'Thanh toán PO-2102 theo hóa đơn 0000803 (Công ty TNHH Công nghệ Việt Phát)', NULL, 'Chờ duyệt', NULL),
 ('PC-2103', 'Phòng Mua sắm', 'Lê Thu Hà', 25200000, 'Thanh toán PO-2103 theo hóa đơn 0000804 (Công ty CP Vật tư Nam Sơn)', NULL, 'Chờ duyệt', NULL),
 ('PC-2104', 'Phòng Mua sắm', 'Lê Thu Hà', 17870000, 'Thanh toán PO-2104 theo hóa đơn 0000805 (Công ty TNHH Hạ tầng Minh Tâm)', NULL, 'Chờ duyệt', NULL),
 ('PC-2105', 'Phòng Mua sắm', 'Lê Thu Hà', 34200000, 'Thanh toán PO-2105 theo hóa đơn 0000421 (Công ty CP Viễn thông Đại Dương)', NULL, 'Chờ duyệt', NULL),
 ('PC-2106', 'Phòng Mua sắm', 'Lê Thu Hà', 18740000, 'Thanh toán PO-2106 theo hóa đơn 0000807 (Công ty TNHH Thiết bị Trường An)', NULL, 'Chờ duyệt', NULL),
 ('PC-2107', 'Phòng Mua sắm', 'Lê Thu Hà', 75600000, 'Thanh toán PO-2107 theo hóa đơn 0000808 (Công ty CP Công nghệ Bắc Hà)', NULL, 'Chờ duyệt', NULL),
 ('PC-2999', 'Phòng Hành chính', 'Trần Quốc Bảo', 6500000, 'Thanh toán thuê phòng họp quý II (ngoài đợt đối chiếu mua sắm)', NULL, 'Chờ duyệt', NULL);

INSERT INTO mails VALUES
 ('M-2100', 'ketoan@thienlong.vn', 'congno@hoabinh.vn', 'Gửi hóa đơn điện tử 0000801 cho đơn PO-2100', 'Kính gửi Phòng Kế toán,

Công ty TNHH Thiết bị Thiên Long gửi kèm tệp hóa đơn điện tử XML (HD_0000801_1.xml) cho đơn hàng PO-2100 (phiếu chi PC-2100).
Trân trọng.', '2026-08-22 08:10', 'HD_0000801_1.xml'),
 ('M-2101', 'hoadon@donga.vn', 'congno@hoabinh.vn', 'Gửi hóa đơn điện tử 0000802 cho đơn PO-2101', 'Kính gửi Phòng Kế toán,

Công ty CP Giải pháp Đông Á gửi kèm tệp hóa đơn điện tử XML (HD_0000802_2.xml) cho đơn hàng PO-2101 (phiếu chi PC-2101).
Trân trọng.', '2026-08-22 08:15', 'HD_0000802_2.xml'),
 ('M-2102', 'billing@vietphat.vn', 'congno@hoabinh.vn', 'Gửi hóa đơn điện tử 0000803 cho đơn PO-2102', 'Kính gửi Phòng Kế toán,

Công ty TNHH Công nghệ Việt Phát gửi kèm tệp hóa đơn điện tử XML (HD_0000803_3.xml) cho đơn hàng PO-2102 (phiếu chi PC-2102).
Trân trọng.', '2026-08-22 08:20', 'HD_0000803_3.xml'),
 ('M-2103', 'ketoan@namson.vn', 'congno@hoabinh.vn', 'Gửi hóa đơn điện tử 0000804 cho đơn PO-2103', 'Kính gửi Phòng Kế toán,

Công ty CP Vật tư Nam Sơn gửi kèm tệp hóa đơn điện tử XML (HD_0000804_4.xml) cho đơn hàng PO-2103 (phiếu chi PC-2103).
Trân trọng.', '2026-08-22 08:25', 'HD_0000804_4.xml'),
 ('M-2104', 'ar@minhtam.vn', 'congno@hoabinh.vn', 'Gửi hóa đơn điện tử 0000805 cho đơn PO-2104', 'Kính gửi Phòng Kế toán,

Công ty TNHH Hạ tầng Minh Tâm gửi kèm tệp hóa đơn điện tử XML (HD_0000805_5.xml) cho đơn hàng PO-2104 (phiếu chi PC-2104).
Trân trọng.', '2026-08-22 08:30', 'HD_0000805_5.xml'),
 ('M-2105', 'congno@daiduong.vn', 'congno@hoabinh.vn', 'Gửi hóa đơn điện tử 0000421 cho đơn PO-2105', 'Kính gửi Phòng Kế toán,

Công ty CP Viễn thông Đại Dương gửi kèm tệp hóa đơn điện tử XML (HD_0000421_6.xml) cho đơn hàng PO-2105 (phiếu chi PC-2105).
Trân trọng.', '2026-08-22 08:35', 'HD_0000421_6.xml'),
 ('M-2106', 'ketoan@truongan.vn', 'congno@hoabinh.vn', 'Gửi hóa đơn điện tử 0000807 cho đơn PO-2106', 'Kính gửi Phòng Kế toán,

Công ty TNHH Thiết bị Trường An gửi kèm tệp hóa đơn điện tử XML (HD_0000807_7.xml) cho đơn hàng PO-2106 (phiếu chi PC-2106).
Trân trọng.', '2026-08-22 08:40', 'HD_0000807_7.xml'),
 ('M-2107', 'billing@bacha.vn', 'congno@hoabinh.vn', 'Gửi hóa đơn điện tử 0000808 cho đơn PO-2107', 'Kính gửi Phòng Kế toán,

Công ty CP Công nghệ Bắc Hà gửi kèm tệp hóa đơn điện tử XML (HD_0000808_8.xml) cho đơn hàng PO-2107 (phiếu chi PC-2107).
Trân trọng.', '2026-08-22 08:45', 'HD_0000808_8.xml');
