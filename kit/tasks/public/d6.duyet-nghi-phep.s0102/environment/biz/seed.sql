CREATE TABLE employees (id TEXT PRIMARY KEY, name TEXT NOT NULL, title TEXT NOT NULL, dept TEXT NOT NULL, hired_on TEXT);
CREATE TABLE leave_requests (id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, kind TEXT NOT NULL, date_from TEXT NOT NULL, date_to TEXT NOT NULL,
  days INTEGER NOT NULL, reason TEXT, submitted_on TEXT, status TEXT NOT NULL, reason_code TEXT, note TEXT, attachment TEXT);
CREATE TABLE leave_balances (employee_id TEXT, year INTEGER, kind TEXT, entitled INTEGER NOT NULL, used INTEGER NOT NULL,
  PRIMARY KEY (employee_id, year, kind));
CREATE TABLE holidays (day TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);

INSERT INTO employees (id, name, title, dept, hired_on) VALUES
 ('NV-479', 'Hoàng Thu Giang', 'Trưởng nhóm', 'Phòng Kế toán', '2024-11-05'),
 ('NV-712', 'Trần Quốc Bảo', 'Nhân viên', 'Phòng Kế toán', '2024-05-26');

INSERT INTO leave_requests (id, employee_id, kind, date_from, date_to, days, reason, submitted_on, status, reason_code, note, attachment) VALUES
 ('NP-6102', 'NV-479', 'Phép năm', '2026-09-03', '2026-09-11', 7, 'Đưa bố mẹ đi khám bệnh', '2026-08-10', 'Chờ duyệt', NULL, NULL, NULL),
 ('NP-6145', 'NV-712', 'Phép năm', '2026-08-18', '2026-08-21', 4, 'Du lịch cùng gia đình', '2026-08-10', 'Chờ duyệt', NULL, NULL, NULL);

INSERT INTO leave_balances (employee_id, year, kind, entitled, used) VALUES
 ('NV-479', 2026, 'Phép năm', 12, 8),
 ('NV-712', 2026, 'Phép năm', 12, 6);

INSERT INTO holidays (day, name) VALUES
 ('2026-01-01', 'Tết Dương lịch'),
 ('2026-04-30', 'Ngày Giải phóng miền Nam'),
 ('2026-05-01', 'Ngày Quốc tế Lao động'),
 ('2026-09-01', 'Quốc khánh (nghỉ liền kề)'),
 ('2026-09-02', 'Quốc khánh');

INSERT INTO employees (id, name, title, dept, hired_on) VALUES
  ('NV-464', 'Đinh Xuân Phúc', 'Phó trưởng phòng', 'Phòng Mua hàng', '2022-10-11'),
  ('NV-465', 'Bùi Công Kiên', 'Trưởng phòng', 'Phòng Kỹ thuật', '2019-01-24'),
  ('NV-466', 'Dương Quốc Thắng', 'Trưởng nhóm', 'Phòng Mua hàng', '2017-05-20'),
  ('NV-467', 'Vũ Hồng Vy', 'Chuyên viên', 'Phòng Chăm sóc khách hàng', '2024-02-04'),
  ('NV-468', 'Tô Công Lộc', 'Phó trưởng phòng', 'Phòng Kế toán', '2014-06-23'),
  ('NV-469', 'Lương Mỹ Lan', 'Chuyên viên', 'Phòng Kỹ thuật', '2015-12-16'),
  ('NV-470', 'Trịnh Thị Nhung', 'Nhân viên', 'Phòng Nhân sự', '2014-05-17'),
  ('NV-471', 'Đinh Khánh Giang', 'Nhân viên', 'Phòng Mua hàng', '2023-02-07'),
  ('NV-472', 'Dương Diệu Uyên', 'Nhân viên', 'Phòng Nhân sự', '2021-08-12'),
  ('NV-473', 'Lê Quốc Thắng', 'Phó trưởng phòng', 'Phòng Kinh doanh', '2024-06-27'),
  ('NV-474', 'Tô Hữu Dũng', 'Nhân viên', 'Phòng Nhân sự', '2025-05-05'),
  ('NV-475', 'Đinh Hữu Khang', 'Kỹ sư', 'Phòng Kỹ thuật', '2021-04-05'),
  ('NV-476', 'Lý Trọng Sơn', 'Phó trưởng phòng', 'Phòng Hành chính', '2019-07-28'),
  ('NV-477', 'Đỗ Phương Thư', 'Trưởng nhóm', 'Phòng Mua hàng', '2023-01-18'),
  ('NV-478', 'Trịnh Đình Khang', 'Trưởng phòng', 'Phòng Kế toán', '2015-02-27');
INSERT INTO leave_requests (id, employee_id, kind, date_from, date_to, days, reason, submitted_on, status, reason_code, note) VALUES
  ('NP-6092', 'NV-473', 'Không lương', '2025-01-23', '2025-01-27', 3, 'Du lịch cùng gia đình', '2025-01-03', 'Đã duyệt', NULL, NULL),
  ('NP-6093', 'NV-469', 'Không lương', '2025-01-24', '2025-01-28', 3, 'Du lịch cùng gia đình', '2025-01-13', 'Từ chối', 'HET_PHEP', NULL),
  ('NP-6094', 'NV-468', 'Phép năm', '2025-02-18', '2025-02-18', 1, 'Nghỉ ngơi sau dự án', '2025-02-02', 'Đã duyệt', NULL, NULL),
  ('NP-6095', 'NV-464', 'Phép năm', '2025-03-17', '2025-03-17', 1, 'Về quê có việc gia đình', '2025-03-14', 'Đã duyệt', NULL, NULL),
  ('NP-6096', 'NV-468', 'Không lương', '2025-03-25', '2025-03-27', 3, 'Du lịch cùng gia đình', '2025-03-20', 'Đã duyệt', NULL, NULL),
  ('NP-6097', 'NV-470', 'Phép năm', '2025-03-27', '2025-03-28', 2, 'Du lịch cùng gia đình', '2025-03-23', 'Đã duyệt', NULL, NULL),
  ('NP-6098', 'NV-474', 'Không lương', '2025-04-14', '2025-04-18', 5, 'Giải quyết thủ tục nhà đất', '2025-04-02', 'Đã duyệt', NULL, NULL),
  ('NP-6099', 'NV-473', 'Phép năm', '2025-08-11', '2025-08-11', 1, 'Đưa con đi học ngày đầu', '2025-08-04', 'Đã duyệt', NULL, NULL),
  ('NP-6100', 'NV-468', 'Việc riêng có lương', '2025-09-04', '2025-09-05', 2, 'Du lịch cùng gia đình', '2025-08-30', 'Đã duyệt', NULL, NULL),
  ('NP-6101', 'NV-478', 'Phép năm', '2025-10-20', '2025-10-20', 1, 'Về quê có việc gia đình', '2025-10-07', 'Đã duyệt', NULL, NULL);
INSERT INTO leave_balances (employee_id, year, kind, entitled, used) VALUES
  ('NV-464', 2025, 'Phép năm', 12, 1),
  ('NV-464', 2026, 'Phép năm', 12, 0),
  ('NV-465', 2025, 'Phép năm', 12, 0),
  ('NV-465', 2026, 'Phép năm', 12, 0),
  ('NV-466', 2025, 'Phép năm', 14, 0),
  ('NV-466', 2026, 'Phép năm', 14, 0),
  ('NV-467', 2025, 'Phép năm', 12, 0),
  ('NV-467', 2026, 'Phép năm', 12, 0),
  ('NV-468', 2025, 'Phép năm', 12, 1),
  ('NV-468', 2026, 'Phép năm', 14, 0),
  ('NV-469', 2025, 'Phép năm', 12, 0),
  ('NV-469', 2026, 'Phép năm', 13, 0),
  ('NV-470', 2025, 'Phép năm', 14, 2),
  ('NV-470', 2026, 'Phép năm', 13, 0),
  ('NV-471', 2025, 'Phép năm', 13, 0),
  ('NV-471', 2026, 'Phép năm', 13, 0),
  ('NV-472', 2025, 'Phép năm', 12, 0),
  ('NV-472', 2026, 'Phép năm', 13, 0),
  ('NV-473', 2025, 'Phép năm', 14, 1),
  ('NV-473', 2026, 'Phép năm', 13, 0),
  ('NV-474', 2025, 'Phép năm', 12, 0),
  ('NV-474', 2026, 'Phép năm', 12, 0),
  ('NV-475', 2025, 'Phép năm', 13, 0),
  ('NV-475', 2026, 'Phép năm', 14, 0),
  ('NV-476', 2025, 'Phép năm', 14, 0),
  ('NV-476', 2026, 'Phép năm', 14, 0),
  ('NV-477', 2025, 'Phép năm', 14, 0),
  ('NV-477', 2026, 'Phép năm', 12, 0),
  ('NV-478', 2025, 'Phép năm', 12, 1),
  ('NV-478', 2026, 'Phép năm', 14, 0);
