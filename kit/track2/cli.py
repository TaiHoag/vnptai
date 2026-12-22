"""Lệnh track2: chạy harness trên bộ task theo cấu hình chuẩn của Track 2 (file track2.json ở gốc kit).
Key, địa chỉ gateway và tên model do BTC gửi riêng cho từng đội; đội ghi vào .env.team ở gốc kit.

    track2 doctor                                       kiểm máy trước khi chạy
    track2 run -p tasks/examples/<task> -a <agent>      chạy thử; task có tests/ thì được chấm ngay trên máy
    track2 batch run --batch-id b0001 --agent-import-path goi.module:Lop
                                                     lượt chính thức: mọi task public, mỗi task một lượt
    track2 batch resume b0001                           chạy tiếp batch bị đứt (máy treo, Ctrl-C), giữ các lượt đã xong
    track2 submit pack b0001                            đóng gói thư mục job thành batch_b0001.zip

track2 chỉ nhận các cờ liệt kê trong trợ giúp.
Trước khi chạy task trong kit, track2 xóa file rác (.DS_Store, __pycache__, ...) trong tasks/ và đối chiếu từng task với
CHECKSUMS.json của kit: task bị sửa thì báo tên và dừng.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__, integrity, pack
from .mtime import pin_mtimes

KEY_NAME = "VNPTAI_API_KEY"
BASE_URL_NAME = "VNPTAI_BASE_URL"
MODELS_NAME = "VNPTAI_MODELS"    # tên model đúng như gateway liệt kê, cách nhau dấu phẩy; tên đầu là model mặc định của Harbor
ENV_HINT = f"{KEY_NAME}, {BASE_URL_NAME} và {MODELS_NAME} theo tài liệu BTC gửi riêng"
BASE_URL = re.compile(r"https?://[^\s/]+(/\S*)?")
MODEL = re.compile(r"[A-Za-z0-9][\w.:/@-]*")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")      # mã batch, tên đội: thành tên thư mục và tên file
HARBOR_VERSION = "0.27.0"
NO_MODEL = {"oracle", "nop"}     # agent có sẵn của Harbor không gọi model: Harbor từ chối --base-url với chúng
MIN_FREE_GB = 30     # khớp README: image nền khoảng 10 GB khi nạp, cộng lớp và log của từng lượt
# Lỗi hạ tầng phía model (gateway, mạng): Harbor tự chạy lại lượt tối đa INFRA_RETRIES lần, và
# `track2 batch resume` chạy lại lượt còn hỏng vì chúng. Lỗi của harness, kể cả hết giờ, không bao giờ được chạy lại.
INFRA_ERRORS = ("ServiceUnavailableError", "InternalServerError", "APIConnectionError", "RateLimitError")
INFRA_RETRIES = 2
# Lỗi dựng hoặc khởi động môi trường trên máy đội, tên lớp đúng như Harbor 0.27 ghi vào exception_info:
# môi trường Docker báo lỗi `docker compose build`/`up` (cả hết đĩa, hết dải mạng) bằng RuntimeError, quá giờ khởi động
# bằng EnvironmentStartTimeoutError, healthcheck của task hỏng bằng HealthcheckError; ghi file trên máy hỏng (hết đĩa)
# là OSError. `track2 batch resume` chỉ chạy lại lượt hỏng vì chúng khi harness chưa bắt đầu (result.json không có
# agent_setup): RuntimeError hay OSError sau lúc đó có thể là lỗi của harness, không được chạy lại.
ENV_ERRORS = ("RuntimeError", "EnvironmentStartTimeoutError", "HealthcheckError", "OSError")
IMAGE_REF = re.compile(r"^\s*(?:FROM\s+(?:--\S+\s+)*|image:\s*[\"']?)([^\s\"']+)", re.M)


def die(message: str):
    raise SystemExit(f"track2: {message}")


def find_kit(start: Path) -> Path:
    start = start.resolve()
    for folder in (start, *start.parents):
        if (folder / "track2.json").is_file():
            return folder
    die("không thấy track2.json; hãy chạy lệnh trong thư mục kit")


def load_env(path: Path) -> dict[str, str]:
    """Đọc file dạng KEY=giá trị. Nhận cả file có BOM (Notepad trên Windows) và dòng `export KEY=...`,
    như cách Harbor đọc --env-file."""
    if not path.is_file():
        die(f"không thấy {path}; tạo file này với {ENV_HINT}")
    env = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, eq, value = re.sub(r"^export\s+", "", line.strip()).partition("=")
        if eq and not name.startswith("#"):
            env[name.strip()] = value.strip().strip("'\"")
    return env


def connection(env: dict[str, str], source: Path) -> tuple[str, list[str]]:
    """Địa chỉ gateway và danh sách tên model trong file env của đội; thiếu hay sai thì dừng và nói rõ dòng nào."""
    base_url = env.get(BASE_URL_NAME, "").rstrip("/")
    if not base_url:
        die(f"{source} chưa có {BASE_URL_NAME}=<địa chỉ gateway BTC gửi>")
    if not BASE_URL.fullmatch(base_url):
        die(f"{BASE_URL_NAME} trong {source} không phải địa chỉ http(s) hợp lệ: {base_url!r}")
    models = [m.strip() for m in env.get(MODELS_NAME, "").split(",") if m.strip()]
    if not models:
        die(f"{source} chưa có {MODELS_NAME}=<tên model BTC gửi, cách nhau dấu phẩy>")
    if bad := [m for m in models if not MODEL.fullmatch(m)]:
        die(f"{MODELS_NAME} trong {source} có tên model không hợp lệ: {', '.join(map(repr, bad))}")
    if len(set(models)) != len(models):
        die(f"{MODELS_NAME} trong {source} có tên model lặp lại")
    return base_url, models


def team_env(env_file: Path) -> tuple[str, str, list[str]]:
    """Key, gateway, model của đội; dừng nếu thiếu bất kỳ giá trị nào."""
    env = load_env(env_file)
    key = env.get(KEY_NAME) or die(f"{env_file} chưa có {KEY_NAME}=<key BTC cấp>")
    return (key, *connection(env, env_file))


def tasks_in(path: Path) -> list[Path]:
    if (path / "task.toml").is_file():
        return [path]
    found = sorted(p for p in path.iterdir() if (p / "task.toml").is_file()) if path.is_dir() else []
    return found or die(f"{path} không phải task hay thư mục chứa task")


def is_public(path: Path) -> bool:
    """Task public không có tests/ nên phải chạy tắt chấm; task ví dụ có tests/ thì chấm ngay."""
    kinds = {(task / "tests").is_dir() for task in tasks_in(path)}
    if len(kinds) > 1:
        die(f"{path} lẫn task có tests/ và task không có; hãy chạy riêng từng loại")
    return not kinds.pop()


def harbor_args(cfg: dict, *, path: Path, env_file: Path, jobs_dir: Path, agent: str | None = None,
                import_path: str | None = None, job_name: str | None = None, attempts: int = 1, concurrent: int = 2,
                include=(), exclude=(), agent_kwargs=(), agent_env=(), base_url: str | None = None,
                models: list[str] | None = None) -> list[str]:
    """Tham số đứng sau chữ `harbor`. Định dạng API và môi trường lấy từ track2.json; gateway và model lấy từ file env
    của đội. Gateway nói giao thức OpenAI: Harbor nhận model dạng `openai/<tên model>` và đưa harness `<tên model>`."""
    args = ["run", "-p", str(path)]
    # Harbor 0.27 coi --agent-import-path là cờ cũ (in cảnh báo mỗi lượt); -a nhận cả tên agent lẫn "module:Lớp".
    args += ["-a", agent or import_path]
    if agent not in NO_MODEL:
        if not base_url or not models:
            die(f"thiếu địa chỉ gateway hoặc tên model; hãy ghi {ENV_HINT} vào file env")
        args += ["-m", f"openai/{models[0]}", "--base-url", base_url, "--api-key-name", KEY_NAME,
                 "--api-format", cfg["api_format"], "--env-file", str(env_file)]
    args += ["-e", cfg["environment"], "-k", str(attempts), "-n", str(concurrent), "-o", str(jobs_dir), "-q", "-y"]
    if job_name:
        args += ["--job-name", job_name]
    args += ["--max-retries", str(INFRA_RETRIES)]
    for error in INFRA_ERRORS:
        args += ["--retry-include", error]
    if is_public(path):
        args.append("--disable-verification")
    for flag, values in (("-i", include), ("-x", exclude), ("--ak", agent_kwargs), ("--ae", agent_env)):
        for value in values:
            args += [flag, value]
    return args


def run_harbor(args: list[str], cwd: Path, env: dict) -> int:
    name = "harbor.exe" if os.name == "nt" else "harbor"
    beside = Path(sys.executable).parent / name
    exe = str(beside) if beside.is_file() else shutil.which("harbor")
    if not exe:
        die(f"chưa cài Harbor; cài kit bằng pip để có harbor=={HARBOR_VERSION}")
    return subprocess.run([exe, *args], cwd=cwd, env=env).returncode


def harbor_env(**extra: str) -> dict:
    """Môi trường cho Harbor. Lệnh `harbor` chạy như console script nên không thấy thư mục hiện tại:
    đưa thư mục đội đang đứng vào đầu PYTHONPATH để --agent-import-path tìm được mã harness của đội.
    `extra` mang VNPTAI_MODELS (và key khi resume): harness chạy trong tiến trình Harbor nên đọc được qua os.environ."""
    paths = [str(Path.cwd()), *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))]
    return {**os.environ, **extra, "PYTHONPATH": os.pathsep.join(paths), "HARBOR_TELEMETRY": "0"}


def pin_tasks(*roots: Path) -> None:
    """Giờ sửa theo nội dung trước khi Harbor dựng image (mtime.py): tránh Docker lấy file của task khác."""
    failed = pin_mtimes(*roots)
    if failed:
        print(f"CẢNH BÁO: không đặt được giờ sửa cho {len(failed)} file (ví dụ {failed[0]}); Docker có thể dựng task "
              "bằng file cũ. Hãy kiểm quyền ghi trên thư mục task.", file=sys.stderr)


def checksums(kit: Path, *, required: bool) -> dict | None:
    try:
        sums = integrity.load(kit)
    except ValueError as e:
        die(f"{e}; hãy lấy lại kit")
    if sums is None and required:
        die(f"kit thiếu {integrity.CHECKSUMS} (danh sách checksum task); hãy lấy lại kit")
    return sums


def stop_on_changed_tasks(problems: list[str]) -> None:
    if problems:
        die("task trong kit khác bản đã phát, lượt chạy trên task đó sẽ bị 0 điểm:\n  " + "\n  ".join(problems)
            + "\nHãy chép lại các task này từ kit gốc (giải nén lại kit) rồi chạy lại.")


def clean_junk(root: Path) -> None:
    if removed := integrity.remove_junk(root):
        print(f"track2: đã xóa {len(removed)} file rác trong {root} (ví dụ {removed[0].name})", file=sys.stderr)


def check_public(kit: Path) -> None:
    """Trước lượt chính thức: xóa file rác trong tasks/ rồi so cả tasks/public với CHECKSUMS.json."""
    sums = checksums(kit, required=True)
    clean_junk(kit / "tasks")
    stop_on_changed_tasks(integrity.split_problems(kit / "tasks" / "public", sums.get("public", {})))


def check_run_path(kit: Path, path: Path) -> None:
    """`track2 run` trên task nằm trong tasks/ của kit: xóa file rác và kiểm checksum; task ngoài kit thì để nguyên."""
    try:
        split = path.relative_to(kit / "tasks").parts[:1]
    except ValueError:
        return
    sums = checksums(kit, required=False)
    if not split or split[0] not in ("public", "examples"):
        return
    clean_junk(path)
    if sums is None:
        print(f"CẢNH BÁO: kit thiếu {integrity.CHECKSUMS}, không kiểm được task có bị sửa không", file=sys.stderr)
        return
    stop_on_changed_tasks(integrity.task_problems(tasks_in(path), sums.get(split[0], {})))


def env_record(jobs: Path, batch_id: str) -> Path:
    """Sổ file env của một batch: file ẩn cạnh thư mục job (không vào gói nộp; `harbor view` chỉ liệt kê thư mục)."""
    return jobs / f".track2-env-{batch_id}.json"


def record_env_file(jobs: Path, batch_id: str, env_file: Path) -> None:
    """Ghi file env đã dùng cho batch để `track2 submit pack` dò key trong đó: Harbor không lưu đường dẫn --env-file."""
    path = env_record(jobs, batch_id)
    try:
        known = json.loads(path.read_text(encoding="utf-8")).get("env_files", []) if path.is_file() else []
    except (OSError, ValueError, AttributeError):
        known = []
    if str(env_file) not in known:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"env_files": [*known, str(env_file)]}, ensure_ascii=False, indent=1), encoding="utf-8")


def used_env_files(jobs: Path, batch_id: str) -> list[Path]:
    path = env_record(jobs, batch_id)
    try:
        return [Path(p) for p in json.loads(path.read_text(encoding="utf-8")).get("env_files", [])]
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def start(a, kit: Path, exec_harbor, *, path: Path, default_env: str, job_name: str | None, attempts: int,
          batch: bool = False) -> int:
    env_file = a.env_file.resolve() if a.env_file else kit / default_env
    base_url, models = None, None
    if a.agent not in NO_MODEL:
        _, base_url, models = team_env(env_file)
    cfg = json.loads((kit / "track2.json").read_text(encoding="utf-8"))
    if batch:
        check_public(kit)
        if a.agent not in NO_MODEL:
            record_env_file(jobs_dir(a, kit), job_name, env_file)
    else:
        check_run_path(kit, path)
    args = harbor_args(cfg, path=path, env_file=env_file, jobs_dir=jobs_dir(a, kit), agent=a.agent,
                       import_path=a.agent_import_path, job_name=job_name, attempts=attempts, concurrent=a.n_concurrent,
                       include=getattr(a, "include", ()), exclude=getattr(a, "exclude", ()),
                       agent_kwargs=a.agent_kwarg, agent_env=a.agent_env, base_url=base_url, models=models)
    pin_tasks(path)
    return (exec_harbor or run_harbor)(args, kit, harbor_env(**({MODELS_NAME: ",".join(models)} if models else {})))


def jobs_dir(a, kit: Path) -> Path:
    return a.jobs_dir.resolve() if a.jobs_dir else kit / "jobs"


def cmd_run(a, kit: Path, exec_harbor) -> int:
    return start(a, kit, exec_harbor, path=a.path.resolve(), default_env=".env.team", job_name=a.job_name, attempts=a.n_attempts)


def cmd_batch_run(a, kit: Path, exec_harbor) -> int:
    if not ID.fullmatch(a.batch_id):
        die("mã batch chỉ gồm chữ không dấu, số, '-' và '_', dài tối đa 40 ký tự")
    job = jobs_dir(a, kit) / a.batch_id
    if job.exists():
        die(f"{job} đã có; batch bị đứt thì chạy tiếp bằng `track2 batch resume {a.batch_id}`, muốn chạy mới thì dùng mã khác")
    return start(a, kit, exec_harbor, path=kit / "tasks" / "public", default_env=".env.team", job_name=a.batch_id, attempts=1,
                 batch=True)


def env_failures(job: Path) -> list[Path]:
    """Lượt hỏng vì dựng hoặc khởi động môi trường trên máy đội, trước khi harness bắt đầu (xem ENV_ERRORS)."""
    found = []
    for trial in sorted(p for p in job.iterdir() if p.is_dir()):
        try:
            res = json.loads((trial / "result.json").read_text(encoding="utf-8"))
            error = (res.get("exception_info") or {}).get("exception_type")
            started_env, started_agent = res.get("environment_setup"), res.get("agent_setup")
        except (OSError, ValueError, AttributeError):
            continue
        if error in ENV_ERRORS and started_env and not started_agent:
            found.append(trial)
    return found


def cmd_batch_resume(a, kit: Path, exec_harbor) -> int:
    """Chạy tiếp bằng đúng cấu hình đã ghi trong job: task chưa có lượt, lượt bị ngắt, lượt hỏng vì hạ tầng phía model
    và lượt hỏng vì dựng hay khởi động môi trường trước khi harness bắt đầu. Lượt hết giờ, lượt hỏng vì
    lỗi của harness thì giữ nguyên."""
    if not ID.fullmatch(a.batch_id):
        die("mã batch chỉ gồm chữ không dấu, số, '-' và '_', dài tối đa 40 ký tự")
    job = jobs_dir(a, kit) / a.batch_id
    if not (job / "config.json").is_file():
        die(f"không thấy {job / 'config.json'}; batch này chưa từng chạy, hãy dùng `track2 batch run`")
    env_file = a.env_file.resolve() if a.env_file else kit / ".env.team"
    key, _, models = team_env(env_file)
    check_public(kit)
    record_env_file(jobs_dir(a, kit), a.batch_id, env_file)
    for trial in env_failures(job):
        print(f"track2: chạy lại {trial.name} (môi trường không dựng hoặc không khởi động được, harness chưa chạy)", file=sys.stderr)
        shutil.rmtree(trial)
    args = ["jobs", "resume", "-p", str(job), "-f", "CancelledError"]
    for error in INFRA_ERRORS:
        args += ["-f", error]
    pin_tasks(kit / "tasks")
    # `harbor jobs resume` không nhận --env-file: key đi qua biến môi trường. Gateway và model mặc định lấy từ cấu hình
    # Harbor đã ghi trong job lúc chạy; danh sách model đi qua biến môi trường như lúc chạy.
    return (exec_harbor or run_harbor)(args, kit, harbor_env(**{KEY_NAME: key, MODELS_NAME: ",".join(models)}))


def installed(package: str) -> str:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def git_commit() -> str:
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    except OSError:
        return "unknown"
    return done.stdout.strip() if done.returncode == 0 else "unknown"


def fetch(url: str, key: str) -> tuple[int, bytes]:
    """Mã HTTP và nội dung (tối đa 1 MB) của một lần GET kèm key; (0, b"") khi không kết nối được."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"}), timeout=10) as r:
            return r.status, r.read(10**6)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except OSError:
        return 0, b""


def listed_models(body: bytes) -> set[str] | None:
    """Tên model trong câu trả lời GET /models dạng OpenAI ({"data": [{"id": ...}]}); None khi không đọc được."""
    try:
        data = json.loads(body).get("data")
        return {m["id"] for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)}
    except (ValueError, AttributeError, TypeError, KeyError):
        return None


def images_of(kit: Path) -> list[str]:
    refs = set()
    for task in (t for split in ("public", "examples") if (kit / "tasks" / split).is_dir() for t in sorted((kit / "tasks" / split).iterdir())):
        for name in ("environment/Dockerfile", "environment/docker-compose.yaml", "tests/Dockerfile"):
            if (task / name).is_file():
                refs.update(IMAGE_REF.findall((task / name).read_text(encoding="utf-8")))
    return sorted(refs)


def doctor(kit: Path, *, run=subprocess.run, fetch=fetch, free_bytes: int | None = None,
           harbor_version: str | None = None) -> list[tuple[str, str, str]]:
    """Từng dòng: (tên kiểm tra, "OK" | "LỖI" | "CẢNH BÁO", chi tiết). Không dòng nào chứa giá trị key."""
    def works(*cmd: str) -> bool:
        try:
            return run(list(cmd), capture_output=True, text=True).returncode == 0
        except OSError:
            return False

    rows = []
    version = harbor_version or installed("harbor")
    rows.append(("harbor", "OK" if version == HARBOR_VERSION else "LỖI", f"phiên bản {version}, cần {HARBOR_VERSION}"))
    docker = works("docker", "info")
    rows.append(("docker", "OK" if docker else "LỖI", "Docker đang chạy" if docker else "không gọi được Docker; hãy bật Docker"))
    for name, why in (("compose", "dựng môi trường của task"), ("buildx", "chặn mạng theo danh sách cho phép")):
        ok = works("docker", name, "version")
        rows.append((f"docker {name}", "OK" if ok else "LỖI", f"cần để {why}"))
    free = shutil.disk_usage(kit).free if free_bytes is None else free_bytes
    rows.append(("đĩa", "OK" if free >= MIN_FREE_GB * 1024**3 else "CẢNH BÁO", f"còn {free / 1024**3:.1f} GB, nên có từ {MIN_FREE_GB} GB"))
    for ref in images_of(kit) if docker else []:
        had = works("docker", "image", "inspect", ref)
        ok = had or works("docker", "pull", ref)
        rows.append(("image", "OK" if ok else "LỖI", f"{ref}: " + ("đã có" if had else "vừa kéo về" if ok else "không kéo được")))
    rows += gateway_rows(kit / ".env.team", fetch)
    public = kit / "tasks" / "public"
    n_tasks = len([p for p in public.iterdir() if (p / "task.toml").is_file()]) if public.is_dir() else 0
    ok = n_tasks > 0 and (kit / "RELEASE").is_file()
    rows.append(("kit", "OK" if ok else "LỖI", f"{n_tasks} task public" + ("" if (kit / "RELEASE").is_file() else ", thiếu file RELEASE")))
    return rows


def gateway_rows(env_file: Path, fetch) -> list[tuple[str, str, str]]:
    """Kiểm .env.team đủ key, gateway, model; gateway nhận key; mỗi tên model có trong danh sách gateway phục vụ."""
    env = load_env(env_file) if env_file.is_file() else {}
    missing = [name for name in (KEY_NAME, BASE_URL_NAME, MODELS_NAME) if not env.get(name)]
    if missing:
        return [("gateway", "LỖI", f".env.team chưa có {', '.join(missing)} (ghi {ENV_HINT})")]
    try:
        base_url, models = connection(env, env_file)
    except SystemExit as e:
        return [("gateway", "LỖI", str(e.code).removeprefix("track2: "))]
    code, body = fetch(base_url + "/models", env[KEY_NAME])
    detail = {200: "gọi được", 0: "không kết nối được", 401: "gateway từ chối key", 403: "gateway từ chối key"}.get(code, f"HTTP {code}")
    rows = [("gateway", "OK" if code == 200 else "LỖI", f"{base_url}: {detail}")]
    if code != 200:
        return rows
    served = listed_models(body)
    for model in models:
        if served is None:
            rows.append(("model", "CẢNH BÁO", f"{model}: gateway không trả danh sách model, không kiểm được tên"))
        else:
            rows.append(("model", "OK" if model in served else "LỖI",
                         f"{model}: " + ("gateway phục vụ" if model in served else "gateway không có model này; xem lại tên trong tài liệu BTC")))
    return rows


def report(rows: list[tuple[str, str, str]]) -> int:
    for check, status, detail in rows:
        print(f"{status:9s} {check:15s} {detail}")
    return int(any(status == "LỖI" for _, status, _ in rows))


def cmd_doctor(a, kit: Path, exec_harbor) -> int:
    return report(doctor(kit))


def cmd_submit_pack(a, kit: Path, exec_harbor) -> int:
    if not ID.fullmatch(a.batch_id):
        die("mã batch chỉ gồm chữ không dấu, số, '-' và '_', dài tối đa 40 ký tự")
    if a.team is not None and not ID.fullmatch(a.team):
        die("tên đội chỉ gồm chữ không dấu, số, '-' và '_', dài tối đa 40 ký tự")
    job = jobs_dir(a, kit) / a.batch_id
    if not job.is_dir():
        die(f"không thấy thư mục job {job}; chạy `track2 batch run --batch-id {a.batch_id}` trước")
    release = (kit / "RELEASE").read_text(encoding="utf-8").strip() if (kit / "RELEASE").is_file() else ""
    if not release:
        die("kit thiếu file RELEASE (tên bản phát hành); hãy lấy lại kit")
    sums = checksums(kit, required=False)
    errors, warnings = pack.check_job(job, [t.name for t in tasks_in(kit / "tasks" / "public")],
                                      sums.get("public") if sums else None)
    for warning in warnings:
        print(f"CẢNH BÁO: {warning}", file=sys.stderr)
    if errors:
        die("; ".join(errors))
    if leak := pack.find_secret(job, gateway_keys(kit, jobs_dir(a, kit), a.batch_id, a.env_file)):
        die(f"{leak} chứa key gateway; không đóng gói để key không lọt ra ngoài")
    manifest = pack.build_manifest(job, team=a.team, batch_id=a.batch_id, release=release,
                                   harness_version=a.harness_version or git_commit(), harbor_version=installed("harbor"))
    out = pack.write_zip(job, manifest, kit / f"batch_{a.batch_id}.zip")
    if (size := out.stat().st_size) > pack.MAX_ZIP_BYTES:
        out.unlink()
        die(f"gói nộp {size / 1e6:.0f} MB, vượt giới hạn {pack.MAX_ZIP_BYTES // 10**6} MB; "
            "hãy bớt file lớn harness ghi vào thư mục lượt (ảnh chụp, log) rồi chạy batch mới")
    print(f"{out} ({len(manifest['files'])} file, {size / 1e6:.1f} MB, bản {release})")
    return 0


def gateway_keys(kit: Path, jobs: Path, batch_id: str, extra: list[Path] | None = None) -> list[str]:
    """Mọi key có thể đã dùng khi chạy batch: .env.team, file env track2 đã ghi nhận lúc chạy batch, file do đội chỉ thêm,
    và biến môi trường cùng tên."""
    files = [kit / ".env.team", *used_env_files(jobs, batch_id), *(p.resolve() for p in extra or [])]
    keys = [os.environ.get(KEY_NAME, "")]
    for path in dict.fromkeys(files):
        if path.is_file():
            keys.append(load_env(path).get(KEY_NAME, ""))
        elif path != kit / ".env.team":
            print(f"CẢNH BÁO: không đọc được {path} (file env đã dùng); không dò được key trong file đó", file=sys.stderr)
    return [k for k in dict.fromkeys(keys) if k]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="track2", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"track2 {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p: argparse.ArgumentParser, env_default: str) -> None:
        who = p.add_mutually_exclusive_group(required=True)
        who.add_argument("-a", "--agent", help="tên agent có sẵn của Harbor, ví dụ terminus-2, oracle (lời giải mẫu của task ví dụ)")
        who.add_argument("--agent-import-path", metavar="MODULE:LỚP", help="harness của đội, lớp con BaseAgent của Harbor")
        p.add_argument("-n", "--n-concurrent", type=int, default=2, help="số lượt chạy song song (mặc định 2)")
        p.add_argument("--ak", "--agent-kwarg", dest="agent_kwarg", action="append", default=[], metavar="K=V")
        p.add_argument("--ae", "--agent-env", dest="agent_env", action="append", default=[], metavar="K=V")
        p.add_argument("--env-file", type=Path, help=f"file chứa {KEY_NAME}, {BASE_URL_NAME}, {MODELS_NAME} (mặc định {env_default} ở gốc kit)")
        p.add_argument("-o", "--jobs-dir", type=Path, help="thư mục chứa job (mặc định jobs/ ở gốc kit)")

    sub.add_parser("doctor", help="kiểm máy: Docker, Harbor, đĩa, image, gateway và model").set_defaults(func=cmd_doctor)
    run = sub.add_parser("run", help="chạy thử một task hoặc một thư mục task")
    run.add_argument("-p", "--path", type=Path, required=True, help="task hoặc thư mục task")
    common(run, ".env.team")
    run.add_argument("-k", "--n-attempts", type=int, default=1, help="số lượt mỗi task (mặc định 1)")
    run.add_argument("-i", "--include-task-name", dest="include", action="append", default=[])
    run.add_argument("-x", "--exclude-task-name", dest="exclude", action="append", default=[])
    run.add_argument("--job-name")
    run.set_defaults(func=cmd_run)

    batch = sub.add_parser("batch", help="lượt chạy chính thức ở vòng public").add_subparsers(dest="batch_cmd", required=True)
    batch_run = batch.add_parser("run", help="chạy mọi task public, mỗi task một lượt")
    batch_run.add_argument("--batch-id", required=True, help="mã batch, ví dụ b0001")
    common(batch_run, ".env.team")
    batch_run.set_defaults(func=cmd_batch_run)
    batch_resume = batch.add_parser("resume", help="chạy tiếp batch bị đứt, giữ các lượt đã xong")
    batch_resume.add_argument("batch_id", help="mã batch đã chạy")
    batch_resume.add_argument("--env-file", type=Path, help=f"file chứa {KEY_NAME}, {BASE_URL_NAME}, {MODELS_NAME} (mặc định .env.team ở gốc kit)")
    batch_resume.add_argument("-o", "--jobs-dir", type=Path, help="thư mục chứa job (mặc định jobs/ ở gốc kit)")
    batch_resume.set_defaults(func=cmd_batch_resume)

    submit = sub.add_parser("submit", help="chuẩn bị bài nộp").add_subparsers(dest="submit_cmd", required=True)
    submit_pack = submit.add_parser("pack", help="đóng gói thư mục job của một batch thành batch_<mã>.zip")
    submit_pack.add_argument("batch_id", help="mã batch đã chạy")
    submit_pack.add_argument("--team", help="chỉ BTC dùng; khi nộp qua cổng, đội được xác định theo tài khoản đăng nhập")
    submit_pack.add_argument("--harness-version", help="phiên bản harness (mặc định: commit git của thư mục hiện tại)")
    submit_pack.add_argument("-o", "--jobs-dir", type=Path, help="thư mục chứa job (mặc định jobs/ ở gốc kit)")
    submit_pack.add_argument("--env-file", type=Path, action="append", default=[],
                             help="file env khác đã dùng khi chạy batch, để dò key trong đó (track2 tự nhớ file đã truyền "
                                  "cho batch run và batch resume)")
    submit_pack.set_defaults(func=cmd_submit_pack)
    return ap


def main(argv: list[str] | None = None, *, exec_harbor=None) -> int:
    a = parser().parse_args(argv)
    return a.func(a, find_kit(Path.cwd()), exec_harbor)
