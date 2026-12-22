File bảng tính `/app/files/data.xlsx` có một bảng ở sheet `Doanh thu` (tiêu đề ở dòng 1, dữ liệu ở dòng 2 tới 94): cột A là mã chi nhánh, cột B là doanh thu, cột C là tháng, cột D là ghi chú. Bảng được nhiều người nhập tay nên cần đọc kỹ các quy định sau.

1. Mã chi nhánh có thể viết thường, có khoảng trắng hoặc dấu gạch nối (`CN05`, `cn05`, `CN-05`, ` CN 05 ` là **cùng một** chi nhánh): so mã sau khi bỏ mọi khoảng trắng và dấu `-`, không phân biệt hoa thường.
2. Doanh thu có ô là số, có ô là chữ như `125.400.000` hoặc `125.400.000 đ` (dấu chấm phân cách hàng nghìn).
3. Cột ghi chú do nhiều người gõ nên cùng một ý có thể viết khác nhau; đọc theo **nghĩa** của ghi chú. Dòng mà ghi chú cho biết số **tạm tính, chưa chốt** (ví dụ `Tạm tính`) **không tham gia so sánh** và cột E của nó để trống. Ghi chú chỉ nhắc tới tạm tính hay điều chỉnh nhưng cho biết dòng là số đã chốt bình thường (ví dụ `Đã chốt, không còn tạm tính`) thì dòng đó là dòng thường.
4. Dòng mà ghi chú cho biết là **điều chỉnh** (bổ sung hay giảm trừ doanh thu của một tháng, ví dụ `Điều chỉnh`) không phải một tháng riêng: số của nó (có thể âm) phải **cộng vào doanh thu của dòng gốc cùng chi nhánh và cùng tháng** (dòng không phải điều chỉnh hay tạm tính; mỗi chi nhánh mỗi tháng có đúng một dòng như vậy). So sánh trên doanh thu đã cộng điều chỉnh, ghi kết quả ở dòng gốc đó; dòng điều chỉnh luôn để trống cột E.
5. Cột tháng ghi nhiều dạng: `03/2026`, `3/2026`, `T03/2026`, `Tháng 3/2026` đều là **cùng một** tháng 3 năm 2026.
6. Sheet `Sáp nhập` liệt kê các chi nhánh đã sáp nhập (cột A chi nhánh cũ, cột B chi nhánh nhận, cột C tháng hiệu lực). Kể từ tháng hiệu lực (tính cả tháng đó), doanh thu của chi nhánh cũ **cộng vào doanh thu cùng tháng của chi nhánh nhận** (cộng vào dòng gốc của chi nhánh nhận ở tháng đó; mỗi bên đã cộng điều chỉnh của mình trước). Các dòng của chi nhánh cũ từ tháng hiệu lực trở đi không còn tham gia so sánh và để trống cột E; các tháng trước đó vẫn tính cho chi nhánh cũ như bình thường.
7. Một vài ô doanh thu ghi bằng USD (ví dụ `1.250 USD`, dấu chấm phân cách hàng nghìn). Sheet `Tỷ giá` (tiêu đề ở dòng 1) cho tỷ giá VND/USD của từng tháng (cột A tháng dạng `MM/YYYY`, cột B tỷ giá): quy đổi sang VND theo tỷ giá **của tháng ghi ở dòng đó** trước khi cộng điều chỉnh, sáp nhập và so sánh; số ghi ở cột E là VND.

Ở cột E (`Cao nhất`, tiêu đề đã có), với mỗi chi nhánh ghi **doanh thu lớn nhất của chi nhánh đó** dạng số, chỉ ở dòng chứa doanh thu lớn nhất đó; mọi dòng khác để trống. Nếu doanh thu lớn nhất xuất hiện ở nhiều dòng của một chi nhánh, chỉ ghi ở dòng **đầu tiên** (trên cùng) trong các dòng đó.

Không đổi ô nào khác và không thêm sheet. Lưu kết quả vào `/app/output/data.xlsx`.

Bộ chấm đọc giá trị cuối của file bạn lưu: bạn được dùng công thức, bộ chấm sẽ mở file bằng LibreOffice, tính lại mọi công thức rồi so giá trị kết quả như thường.
