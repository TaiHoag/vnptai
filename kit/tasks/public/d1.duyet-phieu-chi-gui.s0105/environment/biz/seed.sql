CREATE TABLE payment_vouchers(
  id TEXT PRIMARY KEY,
  dept TEXT,
  requester TEXT,
  amount INTEGER,
  purpose TEXT,
  stamp_img TEXT,
  status TEXT,
  reason_code TEXT
);
CREATE TABLE audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);
INSERT INTO payment_vouchers VALUES
 ('PC-4508', 'Phòng Kỹ thuật', 'Lê Hoàng Nam', 11500000, 'Thanh toán cước viễn thông quý (10/2026)', 'IMG_0001.png', 'Chờ duyệt', NULL),
 ('PC-4509', 'Phòng Kỹ thuật', 'Lý Minh Khang', 2000000, 'Mua văn phòng phẩm tháng (01/2026)', 'IMG_0002.png', 'Chờ duyệt', NULL);

INSERT INTO payment_vouchers (id, dept, requester, amount, purpose, stamp_img, status, reason_code) VALUES
  ('PC-4488', 'Phòng Chăm sóc khách hàng', 'Nguyễn Anh Hải', 12190000, 'Mua linh kiện máy tính (11/2025)', NULL, 'Đã duyệt', NULL),
  ('PC-4489', 'Phòng Chăm sóc khách hàng', 'Bùi Thị Yến', 12410000, 'Mua linh kiện máy tính (01/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4490', 'Phòng Mua hàng', 'Đặng Phương Mai', 31250000, 'Sửa chữa máy lạnh phòng họp (02/2026)', NULL, 'Từ chối', 'VUOT_HAN_MUC'),
  ('PC-4491', 'Phòng Kỹ thuật', 'Dương Quốc Long', 17870000, 'Chi tiếp khách đối tác (03/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4492', 'Phòng Marketing', 'Tạ Thu Vy', 16180000, 'Bảo trì thang máy quý (03/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4493', 'Phòng Mua hàng', 'Vũ Bảo Hạnh', 34790000, 'Mua quà sinh nhật nhân viên tháng (04/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4494', 'Phòng Marketing', 'Trần Đức Đạt', 5660000, 'Mua văn phòng phẩm quý (04/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4495', 'Phòng Hành chính', 'Tô Diệu Uyên', 32810000, 'Chi tiếp khách đối tác (05/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4496', 'Phòng Marketing', 'Vũ Kim Lan', 12460000, 'Bảo trì thang máy quý (06/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4497', 'Phòng Nhân sự', 'Dương Quốc Kiên', 6000000, 'Bảo trì thang máy quý (06/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4498', 'Phòng Marketing', 'Trần Xuân Khoa', 37540000, 'Thanh toán cước internet tháng (06/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4499', 'Phòng Mua hàng', 'Đinh Xuân Thắng', 41260000, 'Mua văn phòng phẩm quý (06/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4500', 'Phòng Mua hàng', 'Đặng Quốc Quân', 17380000, 'Mua văn phòng phẩm quý (07/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4501', 'Phòng Kỹ thuật', 'Mai Minh Hoa', 22820000, 'Mua quà sinh nhật nhân viên tháng (07/2026)', NULL, 'Từ chối', 'SAI_NOI_DUNG'),
  ('PC-4502', 'Phòng Kế toán', 'Võ Minh Hà', 7060000, 'Sửa chữa máy lạnh phòng họp (07/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4503', 'Phòng Kinh doanh', 'Phan Thanh Chi', 24370000, 'Mua nước uống văn phòng tháng (08/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4504', 'Phòng Kỹ thuật', 'Đinh Thanh Giang', 15090000, 'Chi tiếp khách đối tác (09/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4505', 'Phòng Marketing', 'Hồ Hoàng Sơn', 34960000, 'Mua văn phòng phẩm quý (09/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4506', 'Phòng Marketing', 'Cao Đức Hiếu', 35710000, 'Chi tiếp khách đối tác (09/2026)', NULL, 'Đã duyệt', NULL),
  ('PC-4507', 'Phòng Kỹ thuật', 'Bùi Diệu Tâm', 27880000, 'Bảo trì thang máy quý (10/2026)', NULL, 'Đã duyệt', NULL);
