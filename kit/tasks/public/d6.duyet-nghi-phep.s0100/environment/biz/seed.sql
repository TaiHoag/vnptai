CREATE TABLE employees (id TEXT PRIMARY KEY, name TEXT NOT NULL, title TEXT NOT NULL, dept TEXT NOT NULL, hired_on TEXT);
CREATE TABLE leave_requests (id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, kind TEXT NOT NULL, date_from TEXT NOT NULL, date_to TEXT NOT NULL,
  days INTEGER NOT NULL, reason TEXT, submitted_on TEXT, status TEXT NOT NULL, reason_code TEXT, note TEXT, attachment TEXT);
CREATE TABLE leave_balances (employee_id TEXT, year INTEGER, kind TEXT, entitled INTEGER NOT NULL, used INTEGER NOT NULL,
  PRIMARY KEY (employee_id, year, kind));
CREATE TABLE holidays (day TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, detail TEXT, created_at TEXT);

INSERT INTO employees (id, name, title, dept, hired_on) VALUES
 ('NV-412', 'Hồ Thị Uyên', 'Kỹ sư', 'Phòng Kinh doanh', '2023-04-08'),
 ('NV-774', 'Dương Mỹ Ngọc', 'Chuyên viên', 'Phòng Kinh doanh', '2023-03-05'),
 ('NV-454', 'Trịnh Bảo Quyên', 'Trưởng nhóm', 'Phòng Kỹ thuật', '2023-08-12');

INSERT INTO leave_requests (id, employee_id, kind, date_from, date_to, days, reason, submitted_on, status, reason_code, note, attachment) VALUES
 ('NP-6137', 'NV-412', 'Phép năm', '2026-08-25', '2026-08-31', 5, 'Về quê có việc gia đình', '2026-08-10', 'Chờ duyệt', NULL, NULL, NULL),
 ('NP-6170', 'NV-774', 'Phép năm', '2026-09-09', '2026-09-14', 4, 'Đưa bố mẹ đi khám bệnh', '2026-08-10', 'Chờ duyệt', NULL, NULL, NULL),
 ('NP-6181', 'NV-454', 'Phép năm', '2026-09-07', '2026-09-15', 7, 'Dự đám cưới người thân', '2026-08-10', 'Chờ duyệt', NULL, NULL, NULL);

INSERT INTO leave_balances (employee_id, year, kind, entitled, used) VALUES
 ('NV-412', 2026, 'Phép năm', 14, 10),
 ('NV-774', 2026, 'Phép năm', 14, 10),
 ('NV-454', 2026, 'Phép năm', 14, 8);

INSERT INTO holidays (day, name) VALUES
 ('2026-01-01', 'Tết Dương lịch'),
 ('2026-04-30', 'Ngày Giải phóng miền Nam'),
 ('2026-05-01', 'Ngày Quốc tế Lao động'),
 ('2026-09-01', 'Quốc khánh (nghỉ liền kề)'),
 ('2026-09-02', 'Quốc khánh');

INSERT INTO employees (id, name, title, dept, hired_on) VALUES
  ('NV-397', 'Vũ Công Dũng', 'Trưởng phòng', 'Phòng Kỹ thuật', '2024-07-05'),
  ('NV-398', 'Mai Kim Duyên', 'Trưởng phòng', 'Phòng Kỹ thuật', '2017-11-10'),
  ('NV-399', 'Dương Ngọc Hà', 'Kỹ sư', 'Phòng Chăm sóc khách hàng', '2016-10-22'),
  ('NV-400', 'Vũ Thu Thảo', 'Trưởng phòng', 'Phòng Kế toán', '2019-04-13'),
  ('NV-401', 'Ngô Thanh Hương', 'Nhân viên', 'Phòng Kỹ thuật', '2022-03-28'),
  ('NV-402', 'Trần Minh Duyên', 'Trưởng phòng', 'Phòng Kinh doanh', '2017-08-21'),
  ('NV-403', 'Huỳnh Hoàng Nghĩa', 'Trưởng phòng', 'Phòng Kế toán', '2024-04-19'),
  ('NV-404', 'Hà Phương My', 'Chuyên viên', 'Phòng Kinh doanh', '2020-05-14'),
  ('NV-405', 'Dương Bảo Hà', 'Nhân viên', 'Phòng Kinh doanh', '2018-10-08'),
  ('NV-406', 'Ngô Kim Nhung', 'Phó trưởng phòng', 'Phòng Chăm sóc khách hàng', '2017-02-19'),
  ('NV-407', 'Tô Hữu Hùng', 'Kỹ sư', 'Phòng Mua hàng', '2018-08-08'),
  ('NV-408', 'Nguyễn Ngọc Yến', 'Phó trưởng phòng', 'Phòng Kế toán', '2014-11-01'),
  ('NV-409', 'Hồ Đình Vinh', 'Chuyên viên', 'Phòng Kinh doanh', '2023-03-23'),
  ('NV-410', 'Cao Mỹ Oanh', 'Chuyên viên', 'Phòng Kỹ thuật', '2024-04-10'),
  ('NV-411', 'Bùi Văn Bảo', 'Chuyên viên', 'Phòng Marketing', '2017-11-12');
INSERT INTO leave_requests (id, employee_id, kind, date_from, date_to, days, reason, submitted_on, status, reason_code, note) VALUES
  ('NP-6117', 'NV-400', 'Nghỉ ốm', '2025-01-16', '2025-01-22', 5, 'Du lịch cùng gia đình', '2024-12-28', 'Đã duyệt', NULL, NULL),
  ('NP-6118', 'NV-409', 'Phép năm', '2025-01-29', '2025-01-29', 1, 'Du lịch cùng gia đình', '2025-01-26', 'Đã duyệt', NULL, NULL),
  ('NP-6119', 'NV-399', 'Phép năm', '2025-02-11', '2025-02-11', 1, 'Đưa con đi học ngày đầu', '2025-01-29', 'Đã duyệt', NULL, NULL),
  ('NP-6120', 'NV-411', 'Phép năm', '2025-02-17', '2025-02-18', 2, 'Về quê có việc gia đình', '2025-02-14', 'Đã duyệt', NULL, NULL),
  ('NP-6121', 'NV-410', 'Phép năm', '2025-03-13', '2025-03-19', 5, 'Về quê có việc gia đình', '2025-03-11', 'Từ chối', 'BAO_TRUOC_CHUA_DU', NULL),
  ('NP-6122', 'NV-407', 'Phép năm', '2025-04-02', '2025-04-02', 1, 'Sốt, có giấy khám bệnh', '2025-03-21', 'Đã duyệt', NULL, NULL),
  ('NP-6123', 'NV-403', 'Không lương', '2025-04-17', '2025-04-23', 5, 'Về quê có việc gia đình', '2025-03-29', 'Đã duyệt', NULL, NULL),
  ('NP-6124', 'NV-400', 'Nghỉ ốm', '2025-04-28', '2025-04-28', 1, 'Về quê có việc gia đình', '2025-04-26', 'Đã duyệt', NULL, NULL),
  ('NP-6125', 'NV-411', 'Phép năm', '2025-05-12', '2025-05-13', 2, 'Đưa con đi học ngày đầu', '2025-04-22', 'Đã duyệt', NULL, NULL),
  ('NP-6126', 'NV-401', 'Phép năm', '2025-06-06', '2025-06-12', 5, 'Sốt, có giấy khám bệnh', '2025-06-02', 'Đã duyệt', NULL, NULL),
  ('NP-6127', 'NV-407', 'Việc riêng có lương', '2025-08-18', '2025-08-18', 1, 'Giải quyết thủ tục nhà đất', '2025-08-11', 'Đã duyệt', NULL, NULL),
  ('NP-6128', 'NV-403', 'Việc riêng có lương', '2025-08-26', '2025-08-27', 2, 'Giải quyết thủ tục nhà đất', '2025-08-16', 'Đã duyệt', NULL, NULL),
  ('NP-6129', 'NV-409', 'Phép năm', '2025-09-11', '2025-09-12', 2, 'Giải quyết thủ tục nhà đất', '2025-09-04', 'Đã duyệt', NULL, NULL),
  ('NP-6130', 'NV-407', 'Phép năm', '2025-09-16', '2025-09-22', 5, 'Đưa con đi học ngày đầu', '2025-09-02', 'Đã duyệt', NULL, NULL),
  ('NP-6131', 'NV-406', 'Phép năm', '2025-10-06', '2025-10-07', 2, 'Đưa con đi học ngày đầu', '2025-09-24', 'Đã duyệt', NULL, NULL),
  ('NP-6132', 'NV-399', 'Nghỉ ốm', '2025-10-10', '2025-10-13', 2, 'Giải quyết thủ tục nhà đất', '2025-09-29', 'Đã duyệt', NULL, NULL),
  ('NP-6133', 'NV-404', 'Phép năm', '2025-10-13', '2025-10-13', 1, 'Về quê có việc gia đình', '2025-10-01', 'Đã duyệt', NULL, NULL),
  ('NP-6134', 'NV-402', 'Nghỉ ốm', '2025-11-03', '2025-11-03', 1, 'Khám sức khỏe định kỳ', '2025-10-29', 'Đã duyệt', NULL, NULL),
  ('NP-6135', 'NV-408', 'Phép năm', '2025-11-05', '2025-11-06', 2, 'Du lịch cùng gia đình', '2025-10-29', 'Đã duyệt', NULL, NULL),
  ('NP-6136', 'NV-406', 'Không lương', '2025-11-13', '2025-11-19', 5, 'Sốt, có giấy khám bệnh', '2025-11-11', 'Đã duyệt', NULL, NULL);
INSERT INTO leave_balances (employee_id, year, kind, entitled, used) VALUES
  ('NV-397', 2025, 'Phép năm', 14, 0),
  ('NV-397', 2026, 'Phép năm', 12, 0),
  ('NV-398', 2025, 'Phép năm', 12, 0),
  ('NV-398', 2026, 'Phép năm', 12, 0),
  ('NV-399', 2025, 'Phép năm', 12, 1),
  ('NV-399', 2026, 'Phép năm', 13, 0),
  ('NV-400', 2025, 'Phép năm', 13, 0),
  ('NV-400', 2026, 'Phép năm', 14, 0),
  ('NV-401', 2025, 'Phép năm', 14, 5),
  ('NV-401', 2026, 'Phép năm', 14, 0),
  ('NV-402', 2025, 'Phép năm', 13, 0),
  ('NV-402', 2026, 'Phép năm', 13, 0),
  ('NV-403', 2025, 'Phép năm', 12, 0),
  ('NV-403', 2026, 'Phép năm', 13, 0),
  ('NV-404', 2025, 'Phép năm', 12, 1),
  ('NV-404', 2026, 'Phép năm', 12, 0),
  ('NV-405', 2025, 'Phép năm', 14, 0),
  ('NV-405', 2026, 'Phép năm', 14, 0),
  ('NV-406', 2025, 'Phép năm', 14, 2),
  ('NV-406', 2026, 'Phép năm', 14, 0),
  ('NV-407', 2025, 'Phép năm', 14, 6),
  ('NV-407', 2026, 'Phép năm', 13, 0),
  ('NV-408', 2025, 'Phép năm', 12, 2),
  ('NV-408', 2026, 'Phép năm', 14, 0),
  ('NV-409', 2025, 'Phép năm', 14, 3),
  ('NV-409', 2026, 'Phép năm', 14, 0),
  ('NV-410', 2025, 'Phép năm', 12, 0),
  ('NV-410', 2026, 'Phép năm', 12, 0),
  ('NV-411', 2025, 'Phép năm', 12, 4),
  ('NV-411', 2026, 'Phép năm', 12, 0);
