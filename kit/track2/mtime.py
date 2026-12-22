"""Đặt giờ sửa của mỗi file theo nội dung, để Docker không dựng task bằng file của task khác.

Docker (BuildKit) giữ bản sao thư mục context đã gửi lần trước, khóa theo tên thư mục. Task nào cũng dựng từ thư mục
tên `environment` (và verifier từ `tests`), nên các task dùng chung bản sao đó. Khi dựng task sau, Docker chỉ gửi lại file
nó cho là đã đổi, và nó so đường dẫn, kích thước, giờ sửa chứ không so nội dung. Git checkout hay giải nén ghi hàng trăm
file trong cùng một giây, nên hai file cùng tên, cùng kích thước nhưng khác nội dung (ví dụ cùng một tài liệu của hai task)
trùng cả ba thứ: image của task sau mang file của task trước. `--no-cache` không chữa được vì đây không phải cache lớp.

Đặt giờ sửa theo mã băm nội dung thì file khác nội dung gần như chắc chắn khác giờ, file giống nhau vẫn cùng giờ
(dựng lại vẫn y hệt). Giờ là số giây chẵn để đi qua zip (định dạng DOS lưu giờ theo bước 2 giây) mà không đổi.
`track2 run`, `track2 batch run` và `track2 batch resume` gọi hàm này trên task trước khi chạy Harbor.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

BASE = 1_577_836_800          # 2020-01-01 00:00:00 UTC
SPAN = 10 * 365 * 24 * 3600   # giờ rơi trong khoảng 10 năm kể từ BASE


def content_mtime(data: bytes) -> int:
    """Giờ sửa (giây, chẵn) suy ra từ nội dung."""
    digest = int.from_bytes(hashlib.sha256(data).digest()[:8], "big")
    return BASE + (digest % (SPAN // 2)) * 2


def pin_mtimes(*roots: Path) -> list[Path]:
    """Đặt giờ sửa theo nội dung cho mọi file thường dưới các thư mục; trả danh sách file không đặt được."""
    failed = []
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                path = Path(dirpath) / name
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    want = content_mtime(path.read_bytes())
                    if path.stat().st_mtime_ns != want * 10**9:
                        os.utime(path, ns=(want * 10**9, want * 10**9))
                except OSError:
                    failed.append(path)
    return failed
