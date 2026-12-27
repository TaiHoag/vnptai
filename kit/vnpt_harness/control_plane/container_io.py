"""Safe container file upload, download, and crash-proof command execution helpers."""

from __future__ import annotations

import asyncio
import base64
import inspect
import os
import posixpath
import shlex
import tempfile
import weakref
from pathlib import Path
from typing import Any

from harbor.environments.base import BaseEnvironment, ExecResult

from .dispatcher import ServiceUnavailableError

MAX_ARGV_BYTES = 60_000
_CHUNK_RAW_BYTES = 24_000  # 24 KB raw -> 32 KB base64 (well below 128 KB Linux MAX_ARG_STRLEN)
_HOST_EXEC_HANGS: weakref.WeakKeyDictionary[Any, int] = weakref.WeakKeyDictionary()


def _get_host_hangs(env: Any) -> int:
    try:
        return int(_HOST_EXEC_HANGS.get(env, 0))
    except TypeError:
        return int(getattr(env, "_vnpt_host_exec_hangs", 0) or 0)


def _set_host_hangs(env: Any, count: int) -> None:
    try:
        if count <= 0:
            _HOST_EXEC_HANGS.pop(env, None)
        else:
            _HOST_EXEC_HANGS[env] = int(count)
    except TypeError:
        try:
            setattr(env, "_vnpt_host_exec_hangs", max(0, int(count)))
        except Exception:
            pass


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


async def exec_safe(
    env: BaseEnvironment,
    command: str,
    *,
    timeout_sec: int = 90,
    _host_grace_sec: float = 15.0,
    _liveness_timeout_sec: float = 8.0,
    _host_timeout_override: float | None = None,
) -> ExecResult:
    """Run a shell command cleanly with a host-side watchdog against hung Docker exec RPCs."""
    eff_timeout = max(5, min(240, int(timeout_sec or 90)))
    host_timeout = (
        max(0.02, float(_host_timeout_override))
        if _host_timeout_override is not None
        else float(eff_timeout) + max(0.05, float(_host_grace_sec))
    )

    class _InnerTimeoutError(Exception):
        pass

    async def _run_inner(cmd_str: str) -> ExecResult:
        try:
            return await env.exec(cmd_str, timeout_sec=eff_timeout)
        except (TimeoutError, asyncio.TimeoutError) as inner_exc:
            raise _InnerTimeoutError(str(inner_exc)) from inner_exc

    try:
        if len(command.encode("utf-8", errors="replace")) > MAX_ARGV_BYTES:
            script_path = "/tmp/work/_cmd.sh"
            await upload_text(env, script_path, command, executable=True)
            run_cmd = f"bash {script_path}"
        else:
            run_cmd = command
        res = await asyncio.wait_for(_run_inner(run_cmd), timeout=host_timeout)
        _set_host_hangs(env, 0)
        return res
    except _InnerTimeoutError as exc:
        _set_host_hangs(env, 0)
        return ExecResult(
            stdout="",
            stderr=(
                f"COMMAND_TIMEOUT (rc=124): Command exceeded {eff_timeout}s ({exc}). "
                "Do NOT run slow sequential loops; use `python3 /tmp/work/extract.py fetch-pages --workers 8 --parse-html` "
                "or Python `concurrent.futures.ThreadPoolExecutor` / bounded batches."
            ),
            return_code=124,
        )
    except (TimeoutError, asyncio.TimeoutError):
        hangs = _get_host_hangs(env) + 1
        _set_host_hangs(env, hangs)
        if hangs >= 2:
            raise ServiceUnavailableError(
                f"Container Docker exec wedged ({hangs} consecutive host watchdog cancels; timeout={host_timeout:.1f}s)."
            )
        # Run a bounded liveness probe to verify the container/daemon is still responsive.
        try:
            probe_res = await asyncio.wait_for(
                env.exec("true", timeout_sec=5),
                timeout=max(0.05, float(_liveness_timeout_sec)),
            )
            probe_rc = getattr(probe_res, "return_code", 0)
            if probe_rc != 0:
                raise ServiceUnavailableError(
                    f"Container failed post-timeout liveness probe (rc={probe_rc}); failing fast for Harbor retry."
                )
        except ServiceUnavailableError:
            raise
        except Exception as probe_exc:
            raise ServiceUnavailableError(
                f"Container failed post-timeout liveness probe ({type(probe_exc).__name__}: {probe_exc}); "
                "failing fast for Harbor retry."
            ) from probe_exc
        return ExecResult(
            stdout="",
            stderr=(
                f"COMMAND_TIMEOUT (rc=124): Host watchdog canceled hung exec after {host_timeout:.1f}s; "
                "container liveness OK. Do NOT run slow sequential loops; use bounded batches or `concurrent.futures`."
            ),
            return_code=124,
        )
    except RuntimeError as exc:
        msg = str(exc)
        if "timed out" in msg.lower() or "timeout" in msg.lower():
            _set_host_hangs(env, 0)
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
