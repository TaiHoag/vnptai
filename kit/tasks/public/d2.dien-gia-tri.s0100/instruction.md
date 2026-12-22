File bảng tính `/app/files/data.xlsx`, sheet `Bảng điểm` là bảng điểm lớp học của trung tâm. Điểm là số nguyên từ 0 đến 10; ô điểm để trống nghĩa là học viên chưa có điểm. Cột `Lớp` được gộp ô theo từng lớp (tên lớp ghi ở dòng đầu của lớp, các dòng dưới thuộc cùng lớp đó).

Phiếu chấm lại của giáo vụ ghi bảy việc, làm hết cả bảy, **lần lượt theo đúng thứ tự**: việc sau xét trên điểm **đã cập nhật** ở các việc trước.

1. Bạn **Lý Tuấn Thái** (lớp K12): cập nhật `KT15` thành **10**.
2. Mọi học viên lớp **K20** còn để trống ô `KT45` (vắng bài): điền **0**, **trừ** học viên có `KT15` bằng 0 (đã nghỉ học, giữ nguyên ô trống).
3. Học viên có **tổng ba điểm** (`KT15` + `KT45` + `Thi cuối`) **cao nhất lớp K21**: ghi `Thi cuối` bằng **10** (học viên còn trống một trong ba điểm thì không được xét).
4. Bạn **Bùi Ngọc Uyên** (lớp K21): cộng thêm **1 điểm** vào `Thi cuối` so với điểm đang có (tối đa 10 điểm).
5. Mọi học viên lớp **K20** có `KT15` **dưới 5** (tức 4 trở xuống): cộng thêm **1 điểm** vào `KT15` (điểm 5 trở lên giữ nguyên).
6. Trong **cả bảng**, mọi học viên có `KT15` **từ 6 trở lên** và `Thi cuối` **từ 3 trở xuống**: ghi `Thi cuối` bằng đúng `KT15` của chính bạn đó (học viên còn trống ô `KT45` thì giữ nguyên `Thi cuối`, không đổi).
7. Sheet `Phiếu phúc khảo` ghi các phiếu phúc khảo điểm `KT45`: áp **mọi phiếu đã được chấp thuận/duyệt áp dụng** vào ô `KT45` của học viên mang mã trên phiếu (cột `Trạng thái` viết bằng lời nhiều cách khác nhau, cần đọc đúng nghĩa: phiếu được duyệt, chấp thuận hay đồng ý điều chỉnh thì áp dụng; phiếu còn chờ duyệt, tạm hoãn, bị từ chối/bác, rút đơn, trả lại hoặc đã hủy thì bỏ qua). Một học viên có nhiều phiếu được áp dụng thì lấy phiếu có **Ngày muộn nhất**. Mã trên phiếu có thể viết thường hoặc thừa dấu cách; sheet phiếu giữ nguyên.

Trong bảng có những học viên trùng họ tên nhưng khác lớp, nên phải đúng lớp. Không đổi ô nào khác và không thêm sheet. Lưu kết quả vào `/app/output/data.xlsx`.

Bộ chấm đọc giá trị cuối của file bạn lưu: bạn được dùng công thức, bộ chấm sẽ mở file bằng LibreOffice, tính lại mọi công thức rồi so giá trị kết quả như thường.
