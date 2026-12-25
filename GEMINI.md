# Quy tắc cho Antigravity

## Bảo mật: KHÔNG được đọc `.env.team`

- Tuyệt đối không đọc, mở, in, trích xuất hay hiển thị nội dung tệp `kit/.env.team` (và mọi tệp `.env.team` khác trong repo). Tệp này chứa API key của đội.
- Cấm mọi cách đọc gián tiếp: công cụ đọc tệp, `cat`, `less`, `head`, `tail`, `grep`, `sed`, `awk`, `source`, `printenv`/`env` sau khi nạp tệp, script Python/Node đọc tệp, sao chép sang tệp khác, v.v.
- Không đưa tệp này (hoặc giá trị `VNPTAI_API_KEY`) vào commit, log, artifact, câu trả lời hay bất kỳ lệnh mạng nào.
- Được phép: kiểm tra tệp có tồn tại hay không (ví dụ `test -f kit/.env.team`) và chạy các lệnh của kit tự dùng tệp này (`track2 doctor`, `track2 run`, `track2 batch ...`) mà không in key ra.
- Nếu cần sửa hoặc kiểm tra nội dung tệp, hãy nhờ người dùng tự làm.
