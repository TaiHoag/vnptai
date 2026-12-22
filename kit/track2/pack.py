"""Đóng gói thư mục job của một batch thành batch_<mã>.zip, kèm manifest.json ghi checksum từng file."""
from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__

# Gói nộp tối đa 200 MB (dung lượng file zip), như giới hạn của cổng nộp bài.
MAX_ZIP_BYTES = 200 * 10**6


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def files_of(job: Path) -> list[Path]:
    return sorted(p for p in job.rglob("*") if p.is_file())


def build_manifest(job: Path, *, team: str | None, batch_id: str, release: str, harness_version: str, harbor_version: str) -> dict:
    # Không ghi đội khi đội tự đóng gói: cổng nộp bài lấy đội từ tài khoản đăng nhập.
    return {"manifest_version": 1, **({"team": team} if team else {}), "batch_id": batch_id, "release": release,
            "harness_version": harness_version, "harbor_version": harbor_version, "track2_version": __version__,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "files": {"job/" + p.relative_to(job).as_posix(): sha256(p) for p in files_of(job)}}


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def trial_task(trial: Path) -> str | None:
    try:
        return read_json(trial / "result.json")["task_name"].split("/")[-1]
    except (KeyError, AttributeError, TypeError):
        return None


def check_job(job: Path, tasks: list[str], checksums: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """Lỗi làm dừng việc đóng gói (BTC sẽ từ chối cả batch); cảnh báo báo trước những lượt sẽ bị 0 điểm.
    checksums: {task: mã} của CHECKSUMS.json, để báo lượt chạy trên task bị sửa."""
    if not (job / "config.json").is_file():
        return [f"{job} thiếu config.json: đây không phải thư mục job của Harbor"], []
    job_id = (read_json(job / "result.json") or {}).get("id")
    errors, warnings, trials, changed = [], [], {}, 0
    if not job_id:
        errors.append(f"{job} thiếu hoặc hỏng result.json của job (Harbor ghi khi chạy); batch này không nộp được")
    for trial in sorted(p for p in job.iterdir() if p.is_dir()):
        task = trial_task(trial)
        if task is None:
            # lượt hỏng vẫn chiếm chỗ của task: tên thư mục lượt là <task>__<mã>
            trials.setdefault(trial.name.rpartition("__")[0] or trial.name, []).append(trial.name)
            warnings.append(f"{trial.name}: thiếu hoặc hỏng result.json, lượt này sẽ được 0 điểm")
            continue
        trials.setdefault(task, []).append(trial.name)
        res = read_json(trial / "result.json")
        if checksums is not None and checksums.get(task) != res.get("task_checksum"):
            changed += 1
            warnings.append(f"{trial.name}: task_checksum khác bản đã phát (task bị sửa khi chạy), lượt này sẽ được 0 điểm")
        if job_id and (read_json(trial / "config.json") or {}).get("job_id") != job_id:
            warnings.append(f"{trial.name}: job_id khác id của job (lượt của batch khác), lượt này sẽ được 0 điểm")
        if not (trial / "agent" / "trajectory.json").is_file():
            warnings.append(f"{trial.name}: thiếu agent/trajectory.json (hợp đồng harness yêu cầu ghi trajectory)")
    if not trials:
        return [*errors, f"{job} không có lượt nào"], warnings
    if changed and changed == sum(trial_task(p) is not None for p in job.iterdir() if p.is_dir()):
        errors.append("mọi lượt đều chạy trên task khác bản đã phát của kit này: batch được chạy bằng kit khác?")
    errors += [f"{task}: có {len(names)} lượt ({', '.join(names)}), mỗi task chỉ được đúng một lượt trong batch"
               for task, names in sorted(trials.items()) if len(names) > 1]
    warnings += [f"{task}: chưa có lượt nào, task này sẽ được 0 điểm" for task in tasks if task not in trials]
    return errors, warnings


def find_secret(job: Path, secrets: list[str]) -> Path | None:
    needles = [s.encode() for s in secrets if s]
    return next((p for p in files_of(job) if any(n in p.read_bytes() for n in needles)), None)


def write_zip(job: Path, manifest: dict, out: Path) -> Path:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        for folder in sorted(p for p in job.rglob("*") if p.is_dir()):      # cả thư mục rỗng: Harbor cần đủ cây thư mục để chấm lại
            z.mkdir("job/" + folder.relative_to(job).as_posix())
        for name in manifest["files"]:
            z.write(job / name.removeprefix("job/"), name)
    return out
