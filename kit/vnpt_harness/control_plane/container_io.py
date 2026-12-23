"""Safe container file upload and command execution helpers (prevents E2BIG / ARG_MAX)."""

from __future__ import annotations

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
) -> None:
    """Write UTF-8 text to `remote_path` via `env.upload_file`, avoiding Linux ARG_MAX."""
    data = content.encode("utf-8", errors="replace")
    upload_fn = getattr(env, "upload_file", None)

    if callable(upload_fn):
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(delete=False) as tf:
                tf.write(data)
                tmp_path = tf.name
            res = upload_fn(Path(tmp_path), remote_path)
            if inspect.isawaitable(res):
                await res
            else:
                await _upload_chunked_via_exec(env, remote_path, data)
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
    else:
        await _upload_chunked_via_exec(env, remote_path, data)

    if executable:
        await env.exec(f"chmod +x {shlex.quote(remote_path)}", timeout_sec=10)


async def exec_safe(
    env: BaseEnvironment,
    command: str,
    *,
    timeout_sec: int = 60,
) -> ExecResult:
    """Run a shell command directly, or upload it to /tmp/work/_cmd.sh when >60 KB."""
    if len(command.encode("utf-8", errors="replace")) > MAX_ARGV_BYTES:
        script_path = "/tmp/work/_cmd.sh"
        await upload_text(env, script_path, command, executable=True)
        return await env.exec(f"bash {script_path}", timeout_sec=timeout_sec)
    return await env.exec(command, timeout_sec=timeout_sec)
