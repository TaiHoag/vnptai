"""Giữ bộ task trong kit đúng bản đã phát.

Mỗi lượt Harbor ghi `task_checksum` của task đã chạy: mã băm cả thư mục task (thư viện dirhash, sha256), tính trên tên
và nội dung mọi file. Bài nộp bị đối chiếu mã này với bản đã phát, lệch thì lượt đó 0 điểm. Một file rác do hệ điều hành
tạo cũng làm lệch mã, ví dụ `.DS_Store` mà Finder trên macOS ghi khi mở thư mục task, hay `__pycache__` của Python.

Kit kèm CHECKSUMS.json ghi mã của từng task (giống `task_checksum`, không bí mật). Trước khi chạy, `track2` xóa file rác
trong tasks/ rồi tính lại mã: task nào lệch thì báo tên và dừng, để đội lấy lại task đó thay vì mất điểm mà không biết.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

CHECKSUMS = "CHECKSUMS.json"
JUNK_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
JUNK_DIRS = {"__pycache__"}


def is_junk_file(name: str) -> bool:
    """File hệ điều hành tự tạo: `.DS_Store`, `Thumbs.db`, `desktop.ini`, và `._*` (macOS ghi khi chép sang đĩa khác)."""
    return name in JUNK_FILES or name.startswith("._")


def remove_junk(root: Path) -> list[Path]:
    """Xóa file rác và thư mục `__pycache__` dưới root; trả danh sách đã xóa."""
    removed = []
    if not root.is_dir():
        return removed
    for dirpath, dirs, files in os.walk(root):
        for name in [d for d in dirs if d in JUNK_DIRS]:
            path = Path(dirpath) / name
            if path.is_symlink():
                path.unlink()
            else:
                shutil.rmtree(path)
            dirs.remove(name)
            removed.append(path)
        for name in files:
            if is_junk_file(name):
                path = Path(dirpath) / name
                path.unlink()
                removed.append(path)
    return sorted(removed)


def task_checksum(task: Path) -> str:
    """Mã của một task, tính đúng như Harbor ghi vào `task_checksum` của mỗi lượt (harbor/models/task/task.py)."""
    from dirhash import dirhash          # cài cùng Harbor

    return dirhash(task, "sha256")


def load(kit: Path) -> dict | None:
    """CHECKSUMS.json của kit: {"public": {task: mã}, "examples": {task: mã}}; None khi kit không có file này."""
    path = kit / CHECKSUMS
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(isinstance(data.get(s, {}), dict) for s in ("public", "examples")):
        raise ValueError(f"{path} sai định dạng")
    return data


def split_problems(split_dir: Path, expected: dict[str, str]) -> list[str]:
    """So cả một thư mục task (ví dụ tasks/public) với danh sách: thiếu task, thừa task, task bị sửa."""
    present = {p.name: p for p in split_dir.iterdir() if p.is_dir()} if split_dir.is_dir() else {}
    problems = [f"{name}: thiếu thư mục task" for name in sorted(expected.keys() - present.keys())]
    problems += [f"{name}: không có trong bản phát hành" for name in sorted(present.keys() - expected.keys())]
    problems += task_problems([present[name] for name in sorted(present.keys() & expected.keys())], expected)
    return problems


def task_problems(tasks: list[Path], expected: dict[str, str]) -> list[str]:
    problems = []
    for task in tasks:
        want = expected.get(task.name)
        if want is None:
            problems.append(f"{task.name}: không có trong bản phát hành")
        elif task_checksum(task) != want:
            problems.append(f"{task.name}: nội dung khác bản đã phát")
    return problems
