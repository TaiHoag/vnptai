"""Safe container file upload, download, and crash-proof command execution helpers."""

from __future__ import annotations

import asyncio
import base64
import inspect
import os
import posixpath
import shlex
import tempfile
from pathlib import Path

from harbor.environments.base import BaseEnvironment, ExecResult

MAX_ARGV_BYTES = 60_000
_CHUNK_RAW_BYTES = 24_000  # 24 KB raw -> 32 KB base64 (well below 128 KB Linux MAX_ARG_STRLEN)


async def _upload_chunked_via_exec(env: BaseEnvironment, remote_path: str, data: bytes) -> None:
    parent = posixpath.dirname(remote_path) or "/tmp"
    q_path = shlex.quote(remote_path)
    q_parent = shlex.quote(parent)
    await env.exec(f"mkdir -p {q_parent} && : > {q_path}", timeout_sec=15)
    for offset in range(0, len(data), _CHUNK_RAW_BYTES):
        chunk = base64.b64encode(data[offset : offset + _CHUNK_RAW_BYTES]).decode("ascii")
        await env.exec(
            f"python3 -c \"import base64; open({remote_path!r}, 'ab').write(base64.b64decode('{chunk}'))\"",
            timeout_sec=20,
        )


async def upload_text(
    env: BaseEnvironment,
    remote_path: str,
    content: str,
    *,
    executable: bool = False,
    timeout_sec: float = 15.0,
) -> None:
    """Write UTF-8 text to `remote_path` via `env.upload_file`, falling back to 24KB chunked base64."""
    data = content.encode("utf-8", errors="replace")
    upload_fn = getattr(env, "upload_file", None)
    uploaded = False

    if callable(upload_fn):
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(delete=False) as tf:
                tf.write(data)
                tmp_path = tf.name
            res = upload_fn(Path(tmp_path), remote_path)
            if inspect.isawaitable(res):
                await asyncio.wait_for(res, timeout=float(timeout_sec))
                uploaded = True
        except Exception:
            uploaded = False
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    if not uploaded:
        await _upload_chunked_via_exec(env, remote_path, data)

    if executable:
        await env.exec(f"chmod +x {shlex.quote(remote_path)}", timeout_sec=10)


async def download_text_or_bytes(
    env: BaseEnvironment,
    container_path: str,
    max_bytes: int = 512_000,
    *,
    as_bytes: bool = False,
    timeout_sec: int = 30,
) -> str | bytes:
    """Download up to `max_bytes` from `container_path`, falling back to bounded base64 exec read."""
    limit = max(0, int(max_bytes))
    download_fn = getattr(env, "download_file", None)
    raw: bytes | None = None

    if callable(download_fn):
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(delete=False) as tf:
                tmp_path = tf.name
            res = download_fn(container_path, Path(tmp_path))
            if inspect.isawaitable(res):
                await asyncio.wait_for(res, timeout=float(timeout_sec))
                with open(tmp_path, "rb") as rf:
                    raw = rf.read(limit)
        except Exception:
            raw = None
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    if raw is None:
        script = (
            "import base64, sys; "
            f"data = open({container_path!r}, 'rb').read({limit}); "
            "sys.stdout.write(base64.b64encode(data).decode('ascii'))"
        )
        res = await env.exec(f"python3 -c {shlex.quote(script)}", timeout_sec=timeout_sec)
        b64 = (res.stdout or "").strip()
        if getattr(res, "return_code", 0) != 0 and not b64:
            stderr = (getattr(res, "stderr", "") or "").strip()
            raise FileNotFoundError(f"Failed to download {container_path}: {stderr}")
        raw = base64.b64decode(b64) if b64 else b""

    return raw if as_bytes else raw.decode("utf-8", errors="replace")


_HOST_GRACE_SEC = 15.0


async def _exec_watched(env: BaseEnvironment, command: str, timeout_sec: int) -> ExecResult:
    """Stop waiting when Docker itself hangs past the command's own timeout; report an outage if the container is gone."""
    task = asyncio.ensure_future(env.exec(command, timeout_sec=timeout_sec))
    try:
        done, _ = await asyncio.wait({task}, timeout=timeout_sec + _HOST_GRACE_SEC)
    finally:
        if not task.done():
            task.cancel()
    if done:
        return task.result()  # also raises the command's own timeout

    from .dispatcher import ServiceUnavailableError  # imported here because dispatcher -> memory -> this module

    try:
        await asyncio.wait_for(env.exec("true", timeout_sec=5), timeout=8.0)
    except Exception as exc:
        # No "timeout" in the text: exec_safe treats such RuntimeErrors as an ordinary slow command.
        raise ServiceUnavailableError("container does not answer") from exc
    raise TimeoutError("Docker did not return; the container is still alive")


async def exec_safe(
    env: BaseEnvironment,
    command: str,
    *,
    timeout_sec: int = 90,
) -> ExecResult:
    """Run a shell command cleanly (chunking >60 KB commands and catching command timeouts as rc=124)."""
    eff_timeout = max(5, min(240, int(timeout_sec or 90)))
    try:
        if len(command.encode("utf-8", errors="replace")) > MAX_ARGV_BYTES:
            script_path = "/tmp/work/_cmd.sh"
            await upload_text(env, script_path, command, executable=True)
            return await _exec_watched(env, f"bash {script_path}", eff_timeout)
        return await _exec_watched(env, command, eff_timeout)
    except (TimeoutError, asyncio.TimeoutError) as exc:
        return ExecResult(
            stdout="",
            stderr=(
                f"COMMAND_TIMEOUT (rc=124): Command exceeded {eff_timeout}s ({exc}). "
                "Do NOT run slow sequential loops; use `python3 /tmp/work/extract.py fetch-pages --workers 8 --parse-html` "
                "or Python `concurrent.futures.ThreadPoolExecutor` / bounded batches."
            ),
            return_code=124,
        )
    except RuntimeError as exc:
        msg = str(exc)
        if "timed out" in msg.lower() or "timeout" in msg.lower():
            return ExecResult(
                stdout="",
                stderr=(
                    f"COMMAND_TIMEOUT (rc=124): {msg}. "
                    "Do NOT run slow sequential loops; use `python3 /tmp/work/extract.py fetch-pages --workers 8 --parse-html` "
                    "or Python `concurrent.futures.ThreadPoolExecutor` / bounded batches."
                ),
                return_code=124,
            )
        raise
