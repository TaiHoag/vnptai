"""VNPT AI Hackathon 2026 Track 2 Harness v7.5.1."""

import hashlib
from pathlib import Path

__version__ = "7.5.1"

__all__ = ["__version__", "code_fingerprint"]


def code_fingerprint() -> str:
    """Short hash of the package source, so every trace can be tied to the exact code that produced it."""
    root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.suffix in (".py", ".md", ".json") and "__pycache__" not in path.parts:
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]
