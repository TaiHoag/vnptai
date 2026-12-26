"""Pure-stdlib container bootstrap package deployed to /tmp/work/."""

from __future__ import annotations

from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parent


def load_bundle() -> dict[str, str]:
    """Return {filename: source_text} for all .py modules in container_pkg/ (excluding __init__.py)."""
    bundle: dict[str, str] = {}
    for py_file in sorted(_PKG_DIR.glob("*.py")):
        if py_file.name == "__init__.py" or not py_file.is_file():
            continue
        bundle[py_file.name] = py_file.read_text(encoding="utf-8")
    return bundle


__all__ = ["load_bundle"]
