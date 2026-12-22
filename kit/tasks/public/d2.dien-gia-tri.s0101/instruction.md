File bảng tính `/app/files/data.xlsx`, sheet `Bảng điểm` là bảng điểm lớp học của trung tâm. Điểm là số nguyên từ 0 đến 10; ô điểm để trống nghĩa là học viên chưa có điểm. Cột `Lớp` được gộp ô theo từng lớp (tên lớp ghi ở dòng đầu của lớp).

Giáo vụ gửi sáu việc, làm hết cả sáu, **lần lượt theo đúng thứ tự**: việc sau xét trên điểm **đã cập nhật** ở các việc trước.

1. Học viên mang mã **HV-4091** thi lại bài kiểm tra 45 phút: cập nhật `KT45` thành **5** (điểm cũ đã hủy).
2. Học viên mã **HV-9771** và học viên mã **HV-1541** làm chung bài kiểm tra 15 phút: ghi `KT15` của mã **HV-9771** **bằng** `KT15` của mã **HV-1541**.
3. Học viên mã **HV-3737** được cộng thêm **1 điểm** vào `Thi cuối` so với điểm đang có (tối đa 10 điểm).
4. Học viên mã **HV-8318**: ghi `Thi cuối` bằng **trung bình cộng của `KT15` và `KT45`** của chính bạn đó, **làm tròn thông thường tới số nguyên** (phần lẻ 0,5 làm tròn lên).
5. Trong **cả bảng**, mọi học viên có `KT15` **từ 6 trở lên** và `Thi cuối` **từ 3 trở xuống**: ghi `Thi cuối` bằng đúng `KT15` của chính bạn đó (học viên còn trống ô `KT45` thì giữ nguyên `Thi cuối`, không đổi).
6. Sheet `Phiếu phúc khảo` ghi các phiếu phúc khảo điểm `KT45`: áp **mọi phiếu đã được chấp thuận/duyệt áp dụng** vào ô `KT45` của học viên mang mã trên phiếu (cột `Trạng thái` viết bằng lời nhiều cách khác nhau, cần đọc đúng nghĩa: phiếu được duyệt, chấp thuận hay đồng ý điều chỉnh thì áp dụng; phiếu còn chờ duyệt, tạm hoãn, bị từ chối/bác, rút đơn, trả lại hoặc đã hủy thì bỏ qua). Một học viên có nhiều phiếu được áp dụng thì lấy phiếu có **Ngày muộn nhất**. Mã trên phiếu có thể viết thường hoặc thừa dấu cách; sheet phiếu giữ nguyên.

Mỗi học viên có một mã duy nhất, hãy đọc kỹ từng chữ số. Không đổi ô nào khác và không thêm sheet. Lưu kết quả vào `/app/output/data.xlsx`.

Bộ chấm đọc giá trị cuối của file bạn lưu: bạn được dùng công thức, bộ chấm sẽ mở file bằng LibreOffice, tính lại mọi công thức rồi so giá trị kết quả như thường.
