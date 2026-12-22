The workbook `/app/files/data.xlsx` has the sheet `Sheet1`. Column C (rows 5 to 11) holds one or more product codes separated by semicolons, for example `PRD2;PRD1` or `PRD1;` (a trailing semicolon is possible). The lookup table in columns G and H (from row 5) gives the group of each code.

In column D (rows 5 to 11) write the groups of all codes in the cell on the same row: each **different** group once, in ascending group number, separated by a comma and a space (example `Group 1, Group 2`). Codes that are not in the lookup table are ignored. If none of the codes is found, leave the cell empty.

Do not change any other cell and do not add sheets. Save the result as `/app/output/data.xlsx`.

Bộ chấm đọc giá trị cuối của file bạn lưu: bạn được dùng công thức, bộ chấm sẽ mở file bằng LibreOffice, tính lại mọi công thức rồi so giá trị kết quả như thường.
