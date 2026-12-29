# Starter kit Track 2, VNPT AI Hackathon 2026

Ở Track 2, đội viết **harness**: chương trình điều khiển model VNPT AI làm việc trong một container, bằng dòng lệnh hoặc qua giao diện màn hình (task GUI).
Model do BTC cấp, như nhau cho mọi đội; thứ được chấm là harness.

## Trong kit có gì

| Thành phần | Nội dung |
|---|---|
| `track2/`, `pyproject.toml` | Lệnh `track2` |
| `track2.json` | Cấu hình chuẩn: định dạng gọi model, môi trường chạy. Không sửa file này |
| `tasks/public/` | Task của vòng public. Không có bộ chấm, nên không tự xem điểm được |
| `tasks/examples/` | Task ví dụ, có bộ chấm và lời giải mẫu, để tự xem điểm trên máy mình |
| `RELEASE`, `CHECKSUMS.json`, `IMAGES.txt` | Tên bản phát hành, checksum từng task, danh sách image nền; `track2` dùng, không sửa |

## Bắt đầu

1. Chuẩn bị máy: RAM từ 8 GB, đĩa trống từ 30 GB, mạng tới được gateway của BTC, hệ điều hành Linux x86_64 (khuyến nghị) hoặc Windows: WSL 3.0.5.
   Rồi cài lệnh `track2` trong thư mục kit (cần Python 3.12 trở lên):

   ```bash
   python3 -m venv .venv
   . .venv/bin/activate
   pip install .
   ```

   Lệnh này cài `track2` và `harbor==0.27.0`.
2. Các image nền nằm công khai trên Docker Hub (danh sách trong `IMAGES.txt`, tải về khoảng 1,3 GB): `track2 doctor` ở bước 4 tự kéo image còn thiếu, không cần đăng nhập Docker Hub.
3. Tạo file `.env.team` ở gốc kit với ba dòng, giá trị lấy từ tài liệu BTC gửi riêng cho đội:

   ```
   VNPTAI_API_KEY=<key của đội>
   VNPTAI_BASE_URL=<địa chỉ gateway>
   VNPTAI_MODELS=<tên model 1>,<tên model 2>,<tên model 3>
   ```

   Tên model ghi đúng như tài liệu, cách nhau dấu phẩy.
   Hạn mức hiện tại của mỗi key là 150 triệu token mỗi ngày cho cả ba model (V-Flash 60, V-Swift 50, V-Pro 40 triệu; xem API guide v1.2); nếu có thay đổi, BTC sẽ thông báo tới các đội.
   Không đưa file này vào git và không gửi cho ai.
4. Kiểm máy, gồm cả việc gateway nhận key và phục vụ từng model trong `VNPTAI_MODELS`:

   ```bash
   track2 doctor
   ```

5. Chạy lời giải mẫu của một task ví dụ để thấy bộ chấm làm việc (điểm phải là 1.0):

   ```bash
   track2 run -p tasks/examples/<tên task> -a oracle
   ```

6. Chạy thử một agent có sẵn của Harbor, rồi tới harness của đội:

   ```bash
   track2 run -p tasks/examples/<tên task> -a terminus-2
   track2 run -p tasks/examples/<tên task> --agent-import-path goi_cua_doi.agent:LopAgent
   ```

`track2 run` chạy được cả task public, nhưng task public không có bộ chấm nên lượt chạy không có điểm.

## Viết harness

- Harness là một lớp kế thừa `BaseAgent` của Harbor (có `setup()` và `run()`), đặt trong thư mục đang đứng khi gọi `track2` và truyền bằng `--agent-import-path <thư mục>.<module>:<Lớp>`.
- Lớp phải khai báo nhận địa chỉ gateway và key mà `track2` truyền vào, nếu không Harbor báo `does not support inference connection overrides`:

  ```python
  from harbor.agents.base import AgentCapabilities, BaseAgent
  from harbor.agents.terminus_2.terminus_2 import Terminus2

  class LopAgent(BaseAgent):
      MODEL_CONNECTION = Terminus2.MODEL_CONNECTION
      capabilities = AgentCapabilities(base_url=True)
  ```

  Trong `run()`, `self.model_connection` cho địa chỉ gateway (`resolved_base_url`), key (`api_key`) và tên model đầu tiên trong `VNPTAI_MODELS` (`model_id`).
  Cả danh sách tên model nằm trong biến môi trường `VNPTAI_MODELS` (`os.environ["VNPTAI_MODELS"]`, cách nhau dấu phẩy); trường `model` của mỗi request là một trong các tên này.
  Gateway nhận request dạng OpenAI Chat Completions, gửi `"stream": false` để nhận cả câu trả lời một lần.
- Harness chỉ dùng `environment.exec(...)`, `environment.upload_file(...)`, `environment.download_file(...)` để làm việc với container của task, `self.model_connection` và `VNPTAI_MODELS` để gọi model và `self.logs_dir` để ghi log; không đọc file trên máy, không gọi `docker`, không gọi mạng nào khác ngoài gateway.
- Ghi `trajectory.json` vào `self.logs_dir` sau mỗi bước (nội dung model trả lời và id response của call đó); lượt không có file này không hợp lệ.
- Điểm chấm theo trạng thái harness để lại khi lượt kết thúc (file trong `/app/output`, dữ liệu trên web app), không theo lời harness tự báo.

## Chạy một batch chính thức và đóng gói

Một batch là một lượt chạy liền qua bộ task: mỗi task public đúng một lượt, bằng cấu hình chuẩn, với key đội trong `.env.team`.
Không ghép lượt của nhiều batch vào một gói: lượt của batch khác bị 0 điểm, task có từ hai lượt trở lên thì cả batch bị từ chối.
Batch bị đứt giữa chừng thì chạy tiếp bằng `track2 batch resume`, không chạy batch khác để bù.

1. Chạy batch, mỗi mã batch chỉ dùng một lần (`-n` là số lượt chạy song song, mặc định 2):

   ```bash
   track2 batch run --batch-id b0001 --agent-import-path goi_cua_doi.agent:LopAgent -n 4
   ```

   Trước khi chạy, `track2` kiểm từng task còn đúng bản đã phát; task bị sửa thì `track2` báo tên và dừng, hãy chép lại task đó từ kit gốc.
   Lượt hỏng vì lỗi gateway được chạy lại tự động tối đa 2 lần khi harness để lỗi gọi model nổi lên đúng tên lớp `ServiceUnavailableError`, `InternalServerError`, `APIConnectionError` hay `RateLimitError`.
   Lượt hết giờ hay hỏng vì lỗi của harness không được chạy lại.
2. Batch bị đứt giữa chừng (máy treo, Ctrl-C) thì chạy tiếp, các lượt đã xong được giữ nguyên:

   ```bash
   track2 batch resume b0001
   ```

   Lệnh này chạy task chưa có lượt, lượt bị ngắt, lượt hỏng vì lỗi gateway kể trên hay vì môi trường không khởi động được trên máy đội; lượt hết giờ hay hỏng vì lỗi của harness được giữ nguyên.
3. Đóng gói thư mục job thành `batch_b0001.zip`:

   ```bash
   track2 submit pack b0001
   ```

   Không cần khai tên đội: cổng nộp bài xác định đội theo tài khoản đăng nhập.
   Lệnh báo trước những lượt sẽ bị 0 điểm, và từ chối đóng gói khi key gateway nằm trong file của job, khi một task có nhiều hơn một lượt hay khi gói vượt 200 MB.

## Nộp bài và bảng xếp hạng

- Gói nộp tối đa 200 MB.
- Mỗi đội nộp tối đa 5 lần mỗi ngày, tính theo giờ Việt Nam.
- Mỗi batch đã chấm có điểm riêng, đội xem được điểm của từng lần nộp.
- Bảng xếp hạng lấy điểm cao nhất của mỗi đội trong các batch đã chấm và ghi rõ đó là batch nào; nộp thêm một batch điểm thấp hơn không làm đội tụt hạng.
- Gói bị từ chối ngay lúc nhận (sai định dạng, quá dung lượng) được nộp lại với cùng mã batch; batch đã qua bước nhận thì mã batch đó không nộp lại được nữa, kể cả khi bị từ chối ở bước kiểm cấu hình.

## Lưu ý

- `track2` chỉ nhận các cờ có trong `track2 run --help`, `track2 batch run --help` và `track2 batch resume --help`.
- Không sửa `track2.json` hay các thư mục trong `tasks/`: mỗi lượt ghi checksum của task đã chạy, lượt chạy trên task bị sửa được 0 điểm.
- Không sửa thư mục job sau khi chạy (kết quả, bài làm, trajectory): việc này vi phạm thể lệ.
