"""Layer [G] Guards: Path protection, AST-aware output checks, read-only enforcement, and commit modes."""

from __future__ import annotations

import ast
import io
import posixpath
import re
import shlex
import tokenize
from typing import Literal

CommitMode = Literal["readonly", "safe_output_only", "full_commit"]

DEFAULT_PROTECTED_DIR_NAMES = (
    "files",
    "du_lieu_cu",
    "chia_se",
    "backup",
    "logs",
    "config",
    "ho_so",
)

# Generic whole-task read-only indicators (no hardcoded task-specific Vietnamese overrides).
_READ_ONLY_PATTERNS = (
    "không tạo, sửa, hủy hay xóa",
    "không chỉnh sửa dữ liệu",
    "chỉ tra cứu",
    "chỉ đọc",
    "read-only",
    "read only",
    "do not modify",
    "without modifying",
)

READONLY_BLOCK_RE = re.compile(
    r"("
    r"curl\b[^|;&\n]*(?:-X(?:\s+|['\"],\s*['\"])(?:POST|PUT|DELETE|PATCH)|--data(?:-(?:raw|binary|urlencode))?|(?:[\s'\",])-d(?:[\s'\",])|(?:[\s'\",])-F(?:[\s'\",])|--form\b|--upload-file\b|(?:[\s'\",])-T(?:[\s'\",])|--json\b)"
    r"|/mail/send\b"
    r"|method\s*=\s*['\"](?:POST|PUT|DELETE|PATCH)['\"]"
    r"|urllib\.request\.Request\([^)]*\bdata\s*="
    r"|urllib\.request\.urlopen\([^)]*\bdata\s*="
    r"|\bRequest\([^)]*\bdata\s*="
    r"|\burlopen\([^)]*\bdata\s*="
    r"|\brequests\.(?:post|put|delete|patch)\s*\("
    r"|\bhttpx\.(?:post|put|delete|patch)\s*\("
    r"|http\.client\b[^\n]*['\"](?:POST|PUT|DELETE|PATCH)['\"]"
    r"|\.request\(\s*['\"](?:POST|PUT|DELETE|PATCH)['\"]"
    r"|gui_driver\.py\s+act\b"
    r"|\bxdotool\b"
    r")",
    flags=re.I,
)

# Line-scoped output write regex (NO re.S — eliminates cross-file false positives!).
OUTPUT_WRITE_RE = re.compile(
    r"("
    r">>\s*['\"]?/app/output(?:/|['\"\s]|$)"
    r"|>\s*['\"]?/app/output(?:/|['\"\s]|$)"
    r"|\btee\b[^|;&\n]*/app/output(?:/|['\"\s]|$)"
    r"|\b(?:cp|mv|install|rsync)\b[^|;&\n]+\s+['\"]?/app/output(?:/|['\"\s]|$)"
    r"|\b(?:touch|rm|unlink|chmod|chown|truncate|sed\s+-i)\b[^|;&\n]*/app/output(?:/|['\"\s]|$)"
    r"|\btar\b[^|;&\n]*(?:-C|--directory[=\s])\s*['\"]?/app/output(?:/|['\"\s]|$)"
    r"|\bunzip\b[^|;&\n]*-d\s+['\"]?/app/output(?:/|['\"\s]|$)"
    r"|open\(\s*['\"]/app/output[^'\"]*['\"]\s*,\s*['\"][^'\"]*[wa+x]"
    r"|Path\(\s*['\"]/app/output[^'\"]*['\"]\s*\)\.(?:write_(?:text|bytes)|unlink|rmdir|mkdir|touch|rename|replace)"
    r"|(?:save|to_csv|to_excel|to_json|to_parquet)\(\s*['\"]/app/output"
    r"|shutil\.copy(?:2|file|tree)?\([^,\n]+,\s*[^)\n]*['\"]/app/output"
    r"|shutil\.move\([^)\n]*['\"]/app/output"
    r"|shutil\.rmtree\([^)\n]*['\"]/app/output"
    r"|os\.(?:remove|unlink|rename|replace|rmdir|chmod|chown|truncate|makedirs|mkdir)\([^)\n]*['\"]/app/output"
    r")",
    flags=re.I,
)

_INLINE_PY_RE = re.compile(r"\bpython3?\s+-c\s+(['\"])(.*?)\1", flags=re.S)
_WRITE_PATH_METHODS = frozenset(
    {"write_text", "write_bytes", "unlink", "rmdir", "mkdir", "touch", "rename", "replace"}
)
_SERIALIZE_METHODS = frozenset({"save", "to_csv", "to_excel", "to_json", "to_parquet"})
_OS_MUTATE_ANY_ARG = frozenset({"remove", "unlink", "rmdir", "makedirs", "mkdir", "rename", "replace", "truncate", "chmod", "chown"})
_SHUTIL_DEST_ARG = frozenset({"copy", "copy2", "copyfile", "copytree"})
_SHUTIL_ANY_ARG = frozenset({"move", "rmtree"})
_MUTATING_HTTP_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})
_HTTP_CLIENT_HINTS = ("request", "httpx", "http", "sess", "client", "api", "aiohttp", "urllib")
_CURL_DATA_FLAGS = frozenset({"-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--json", "-F", "--form", "-T", "--upload-file"})
_SUBPROCESS_CALLS = frozenset(
    {"os.system", "os.popen", "subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call", "subprocess.check_output"}
)
_STAGED_SHELL_WRITE_RE = re.compile(
    r"(?:>>?\s*['\"]?/tmp/work/staged_output/|\b(?:cp|mv|tee|install)\b[^|;&\n]+/tmp/work/staged_output/)",
    flags=re.I,
)
_XLSX_PATCH_CALL_RE = re.compile(r"\b(?:xlsx-patch|patch_xlsx|xlsx-create|create_xlsx)\b", flags=re.I)
_XLSX_HINT_RE = re.compile(r"(?:\.xlsx\b|xl/worksheets/|xl/sharedStrings\.xml)", flags=re.I)
_XLSX_XML_HACK_RE = re.compile(
    r"(?:xl/worksheets/|xl/sharedStrings\.xml|\bsharedStrings\b|\bxml\.etree\b|\bElementTree\b|\betree\.Element\b)",
    flags=re.I,
)
_XLSX_ZIP_WRITE_RE = re.compile(
    r"(?:ZipFile\([^)]*['\"][wax]['\"]|\.writestr\s*\(|\bzipfile\.ZipFile\b[^;\n]*mode\s*=\s*['\"][wax])",
    flags=re.I,
)


def _resolve_commit_mode(
    commit_mode: CommitMode | None,
    commit_unlocked: bool | None,
) -> CommitMode:
    if commit_mode is not None:
        if commit_mode not in ("readonly", "safe_output_only", "full_commit"):
            raise ValueError(f"Invalid commit_mode={commit_mode!r}")
        return commit_mode
    if commit_unlocked is not None:
        return "full_commit" if commit_unlocked else "readonly"
    return "readonly"


def _is_under_prefix(path: str, prefix: str) -> bool:
    norm_p = posixpath.normpath(path.strip())
    norm_pref = posixpath.normpath(prefix.strip())
    return norm_p == norm_pref or norm_p.startswith(norm_pref + "/")


def build_input_write_re(input_dirs: list[str] | None = None) -> re.Pattern[str]:
    """Compile regex guarding protected input directories and auth files (/app/.session, /app/.gui_token)."""
    names = set(DEFAULT_PROTECTED_DIR_NAMES)
    for d in input_dirs or []:
        norm = posixpath.normpath(str(d).rstrip("/"))
        if norm.startswith("/app/"):
            leaf = norm[len("/app/") :].split("/")[0]
            if leaf and leaf != "output":
                names.add(re.escape(leaf))
    joined = "|".join(sorted(names) + [r"\.session", r"\.gui_token"])
    mut_cmds = r"(?:rm|mv|cp|touch|chmod|chown|truncate|unlink|sed\s+-i|tee|tar|>>?)"
    return re.compile(
        rf"("
        rf">>?\s*['\"]?/app/(?:{joined})(?:/|['\"\s]|$)"
        rf"|\btee\b[^|;&\n]*/app/(?:{joined})(?:/|['\"\s]|$)"
        rf"|\b(?:rm|sed\s+-i|touch|chmod|chown|truncate|unlink)\b[^|;&\n]*/app/(?:{joined})(?:/|['\"\s]|$)"
        rf"|(?:-c|--cookie-jar)\s+['\"]?/app/\.session"
        rf"|\b(?:cp|mv|install|rsync)\b[^|;&\n]+\s+['\"]?/app/(?:{joined})(?:/|['\"\s]|$)"
        rf"|\btar\b[^|;&\n]*(?:-C|--directory[=\s])\s*['\"]?/app/(?:{joined})(?:/|['\"\s]|$)"
        rf"|\bunzip\b[^|;&\n]*-d\s+['\"]?/app/(?:{joined})(?:/|['\"\s]|$)"
        rf"|\bcd\s+['\"]?/app/(?:{joined})(?:/[^;&\n]*)?['\"]?\s*(?:&&|;|\n)\s*{mut_cmds}\b"
        rf"|open\(\s*['\"]/app/(?:{joined})[^'\"]*['\"]\s*,\s*['\"][^'\"]*[wa+x]"
        rf"|Path\(\s*['\"]/app/(?:{joined})[^'\"]*['\"]\s*\)\.(?:write_(?:text|bytes)|unlink|rmdir|mkdir|touch|rename|replace)"
        rf"|shutil\.copy(?:2|file|tree)?\([^,\n]+,\s*[^)\n]*['\"]/app/(?:{joined})"
        rf"|shutil\.(?:move|rmtree)\([^)\n]*['\"]/app/(?:{joined})"
        rf"|os\.(?:remove|unlink|rename|replace|rmdir|chmod|chown|truncate)\([^)\n]*['\"]/app/(?:{joined})"
        rf")",
        flags=re.I,
    )


INPUT_WRITE_RE = build_input_write_re()


def strip_python_comments_for_guard(code: str) -> str:
    """Strip Python `# ...` comments so governance regexes ignore comment references to paths."""
    if not code or "#" not in code:
        return code
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(code).readline))
        filtered = [tok for tok in tokens if tok.type != tokenize.COMMENT]
        return tokenize.untokenize(filtered)
    except (tokenize.TokenError, IndentationError):
        return "\n".join(
            ln for ln in code.splitlines() if not ln.lstrip().startswith("#")
        )


def is_protected_input_path(path: str, input_dirs: list[str] | None = None) -> bool:
    """Return True if `path` resolves inside any protected input directory or auth token file."""
    norm = posixpath.normpath(path.strip())
    if norm in ("/app/.session", "/app/.gui_token"):
        return True
    protected = {f"/app/{name}" for name in DEFAULT_PROTECTED_DIR_NAMES}
    for d in input_dirs or []:
        n = posixpath.normpath(str(d))
        if n.startswith("/app/") and n != "/app/output":
            protected.add(n)
    return any(norm == p or norm.startswith(p + "/") for p in protected)


def instruction_is_read_only(instruction: str) -> bool:
    """Return True if the task instruction explicitly states a read-only contract."""
    low = (instruction or "").lower()
    return any(p in low for p in _READ_ONLY_PATTERNS)


_EXPECTED_OUTPUT_RE = re.compile(r"/app/output/([A-Za-z0-9._/\-]+\.[A-Za-z0-9]{1,10})\b")


def extract_expected_output_paths(instruction: str) -> list[str]:
    """Deterministically extract concrete `/app/output/<file>` paths explicitly named in `instruction`."""
    found: list[str] = []
    seen: set[str] = set()
    for m in _EXPECTED_OUTPUT_RE.finditer(instruction or ""):
        rel = m.group(1).strip().rstrip(".,;:!?)\"'`")
        # Skip template/wildcard placeholders like `<...>` or `...` or directory-only examples ending in `/`
        if not rel or "..." in rel or "<" in rel or ">" in rel or "*" in rel:
            continue
        full = f"/app/output/{rel}"
        if full not in seen:
            seen.add(full)
            found.append(full)
    return found


_EXPECTED_OUTPUT_DIR_RE = re.compile(r"/app/output/((?:[A-Za-z0-9._\-]+/)+)(?![A-Za-z0-9._\-])")


def extract_expected_output_dirs(instruction: str) -> list[str]:
    """Folders under `/app/output/` that the instruction asks to fill, each ending in '/'."""
    return list(dict.fromkeys(f"/app/output/{m}" for m in _EXPECTED_OUTPUT_DIR_RE.findall(instruction or "") if ".." not in m))


def _eval_path_expr(node: ast.AST, env: dict[str, str]) -> str | None:
    """Best-effort static path resolution for Python AST nodes."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                sub = _eval_path_expr(v.value, env)
                if sub is not None:
                    parts.append(sub)
                else:
                    parts.append("_")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left = _eval_path_expr(node.left, env)
        right = _eval_path_expr(node.right, env)
        if left is not None and right is not None:
            return posixpath.join(left, right)
        if left is not None:
            return posixpath.join(left, "_")
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _eval_path_expr(node.left, env)
        right = _eval_path_expr(node.right, env)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, ast.Call):
        fn_name = _dotted_name(node.func)
        if fn_name in ("Path", "pathlib.Path", "str", "posixpath.normpath", "os.path.normpath", "os.path.abspath"):
            if node.args:
                return _eval_path_expr(node.args[0], env)
        if fn_name in ("os.path.join", "posixpath.join") and node.args:
            resolved = [_eval_path_expr(a, env) or "_" for a in node.args]
            return posixpath.join(*resolved)
    return None


def _dotted_name(node: ast.AST) -> str:
    parts: list[str] = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _mode_is_write(mode_node: ast.AST | None, env: dict[str, str]) -> bool:
    if mode_node is None:
        return False
    val = _eval_path_expr(mode_node, env)
    if val is None:
        return False
    return any(ch in val for ch in ("w", "a", "+", "x"))


def check_python_writes_to_prefix(code: str, prefix: str = "/app/output") -> str | None:
    """AST-based check for Python writes/mutations targeting `prefix` (no print/log false positives)."""
    if not code or not code.strip():
        return None
    if prefix.rstrip("/") not in code:
        return None
    try:
        tree = ast.parse(code)
    except SyntaxError:
        # Partial code snippet (e.g., patch_file): fall back to line-scoped regex.
        cleaned = strip_python_comments_for_guard(code)
        if prefix == "/app/output" and OUTPUT_WRITE_RE.search(cleaned):
            return f"Code snippet matches write pattern targeting {prefix}/."
        return None

    env: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            val = _eval_path_expr(node.value, env)
            if val is not None:
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        env[tgt.id] = val
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            val = _eval_path_expr(node.value, env)
            if val is not None:
                env[node.target.id] = val

    # Second pass with populated env to catch forward-referenced module globals and chained assignments.
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            val = _eval_path_expr(node.value, env)
            if val is not None:
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        env[tgt.id] = val

    def _hits(expr: ast.AST | None) -> str | None:
        if expr is None:
            return None
        resolved = _eval_path_expr(expr, env)
        if resolved and _is_under_prefix(resolved, prefix):
            return resolved
        return None

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn_name = _dotted_name(node.func)
        kw = {k.arg: k.value for k in node.keywords if k.arg}

        # open(path, mode) / io.open / pathlib.Path.open
        if fn_name in ("open", "io.open", "builtins.open"):
            mode_arg = node.args[1] if len(node.args) >= 2 else kw.get("mode")
            path_arg = node.args[0] if node.args else kw.get("file")
            hit = _hits(path_arg)
            if hit and _mode_is_write(mode_arg, env):
                return f"Python open(..., write mode) targets {hit}"
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "open":
            mode_arg = node.args[0] if node.args else kw.get("mode")
            hit = _hits(node.func.value)
            if hit and _mode_is_write(mode_arg, env):
                return f"Path.open(..., write mode) targets {hit}"

        # Path write/mutation methods
        elif isinstance(node.func, ast.Attribute) and node.func.attr in _WRITE_PATH_METHODS:
            hit = _hits(node.func.value)
            if hit:
                return f"Path.{node.func.attr}() targets {hit}"

        # ZipFile(path, 'w'/'a'/'x')
        elif fn_name in ("ZipFile", "zipfile.ZipFile"):
            mode_arg = node.args[1] if len(node.args) >= 2 else kw.get("mode")
            path_arg = node.args[0] if node.args else kw.get("file")
            hit = _hits(path_arg)
            if hit and _mode_is_write(mode_arg, env):
                return f"ZipFile(..., write mode) targets {hit}"

        # os.* mutating calls
        elif fn_name.startswith("os.") and fn_name.split(".")[-1] in _OS_MUTATE_ANY_ARG:
            for arg in list(node.args[:2]) + [v for k, v in kw.items() if k in ("path", "src", "dst")]:
                hit = _hits(arg)
                if hit:
                    return f"{fn_name}() targets {hit}"

        # shutil.copy* (destination only) vs shutil.move / rmtree (any arg)
        elif fn_name.startswith("shutil."):
            short = fn_name.split(".")[-1]
            if short in _SHUTIL_DEST_ARG:
                dst = node.args[1] if len(node.args) >= 2 else kw.get("dst")
                hit = _hits(dst)
                if hit:
                    return f"{fn_name}() destination targets {hit}"
            elif short in _SHUTIL_ANY_ARG:
                for arg in list(node.args[:2]) + [v for k, v in kw.items() if k in ("path", "src", "dst")]:
                    hit = _hits(arg)
                    if hit:
                        return f"{fn_name}() targets {hit}"

        # .save(path), .to_csv(path), .to_excel(path), .to_json(path), .to_parquet(path)
        elif isinstance(node.func, ast.Attribute) and node.func.attr in _SERIALIZE_METHODS:
            arg0 = node.args[0] if node.args else kw.get("path_or_buf") or kw.get("excel_writer") or kw.get("filename")
            hit = _hits(arg0)
            if hit:
                return f".{node.func.attr}() targets {hit}"

        # os.system / subprocess.* executing shell output writes
        elif fn_name in ("os.system", "subprocess.run", "subprocess.Popen", "subprocess.check_call", "subprocess.check_output"):
            cmd_arg = node.args[0] if node.args else kw.get("args")
            if isinstance(cmd_arg, ast.Constant) and isinstance(cmd_arg.value, str):
                if prefix == "/app/output" and OUTPUT_WRITE_RE.search(cmd_arg.value):
                    return f"{fn_name}() executes write targeting {prefix}"
    return None


def _check_inline_python_output_write(cmd: str) -> str | None:
    for m in _INLINE_PY_RE.finditer(cmd):
        snippet = m.group(2)
        hit = check_python_writes_to_prefix(snippet, "/app/output")
        if hit:
            return hit
    # Handle shlex-style single-command python3 -c ... without regex match (escaped quotes)
    try:
        tokens = shlex.split(cmd)
        for i, tok in enumerate(tokens[:-2]):
            if posixpath.basename(tok) in ("python", "python3") and tokens[i + 1] == "-c":
                hit = check_python_writes_to_prefix(tokens[i + 2], "/app/output")
                if hit:
                    return hit
    except ValueError:
        pass
    return None


def _build_import_aliases(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name
                aliases[local] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                aliases[local] = f"{node.module}.{alias.name}"
    return aliases


def _resolve_call_name(fn_name: str, aliases: dict[str, str]) -> str:
    if not fn_name:
        return ""
    if fn_name in aliases:
        return aliases[fn_name]
    parts = fn_name.split(".")
    for i in range(len(parts) - 1, 0, -1):
        prefix = ".".join(parts[:i])
        if prefix in aliases:
            return aliases[prefix] + "." + ".".join(parts[i:])
    return fn_name


def _is_non_none_arg(node: ast.AST | None) -> bool:
    if node is None:
        return False
    if isinstance(node, ast.Constant) and node.value is None:
        return False
    return True


def _mutating_http_method(node: ast.AST | None, env: dict[str, str]) -> str | None:
    if node is None:
        return None
    val = _eval_path_expr(node, env)
    if val is None:
        return None
    upper = val.strip().upper()
    return upper if upper in _MUTATING_HTTP_METHODS else None


def _eval_cmd_from_node(node: ast.AST | None, env: dict[str, str]) -> tuple[str, list[str]]:
    if node is None:
        return "", []
    if isinstance(node, (ast.List, ast.Tuple)):
        toks: list[str] = []
        for elt in node.elts:
            val = _eval_path_expr(elt, env)
            if val is not None:
                toks.append(val)
        return " ".join(toks), toks
    val = _eval_path_expr(node, env)
    if val is not None:
        try:
            toks = shlex.split(val)
        except ValueError:
            toks = val.split()
        return val, toks
    return "", []


def _shell_cmd_mutates(cmd_str: str, tokens: list[str]) -> str | None:
    if not cmd_str and not tokens:
        return None
    low_toks = [t.lower() for t in tokens]
    if any(posixpath.basename(t) == "xdotool" for t in low_toks):
        return "xdotool"
    if any(t.endswith("gui_driver.py") for t in low_toks) and "act" in low_toks:
        return "gui_driver.py act"
    if any(posixpath.basename(t) == "curl" for t in low_toks):
        for i, tok in enumerate(tokens):
            if tok in ("-X", "--request") and i + 1 < len(tokens):
                if tokens[i + 1].strip().upper() in _MUTATING_HTTP_METHODS:
                    return f"curl {tok} {tokens[i + 1]}"
            elif tok.startswith("-X") and tok[2:].strip().upper() in _MUTATING_HTTP_METHODS:
                return f"curl {tok}"
            elif tok.startswith("--request=") and tok.split("=", 1)[1].strip().upper() in _MUTATING_HTTP_METHODS:
                return f"curl {tok}"
            elif tok in _CURL_DATA_FLAGS or tok.startswith(("--data=", "--data-raw=", "--data-binary=", "--data-urlencode=", "--json=", "--form=", "--upload-file=")):
                return f"curl {tok}"
            elif "/mail/send" in tok:
                return "curl /mail/send"
    if any(posixpath.basename(t) == "wget" for t in low_toks):
        for tok in tokens:
            if tok.startswith(("--post-data", "--post-file")) or (
                tok.startswith("--method=") and tok.split("=", 1)[1].strip().upper() in _MUTATING_HTTP_METHODS
            ):
                return f"wget {tok}"
    if cmd_str and READONLY_BLOCK_RE.search(cmd_str):
        return "mutating shell command"
    return None


def _check_python_network_mutations(code: str) -> str | None:
    """AST-based inspection blocking actual HTTP/subprocess/GUI mutation calls while allowing declarative dicts."""
    if not code or not code.strip():
        return None
    try:
        tree = ast.parse(code)
    except SyntaxError:
        cleaned = strip_python_comments_for_guard(code)
        if READONLY_BLOCK_RE.search(cleaned):
            return "unparseable Python snippet matches read-only mutation block pattern"
        return None

    aliases = _build_import_aliases(tree)
    env: dict[str, str] = {}
    for _ in range(2):
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                val = _eval_path_expr(node.value, env)
                if val is not None:
                    for tgt in node.targets:
                        if isinstance(tgt, ast.Name):
                            env[tgt.id] = val
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                val = _eval_path_expr(node.value, env)
                if val is not None:
                    env[node.target.id] = val

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        raw_fn = _dotted_name(node.func)
        fn_name = _resolve_call_name(raw_fn, aliases)
        attr = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        kw = {k.arg: k.value for k in node.keywords if k.arg}

        # 1. urllib.request.Request(..., data=..., method=...)
        if fn_name in ("urllib.request.Request", "Request"):
            data_arg = node.args[1] if len(node.args) >= 2 else kw.get("data")
            if _is_non_none_arg(data_arg):
                return "urllib.request.Request(..., data=...) performs mutating HTTP request"
            method_arg = node.args[4] if len(node.args) >= 5 else kw.get("method")
            m = _mutating_http_method(method_arg, env)
            if m:
                return f"urllib.request.Request(..., method={m!r}) performs mutating HTTP request"
            url_val = _eval_path_expr(node.args[0], env) if node.args else _eval_path_expr(kw.get("url"), env) if kw.get("url") else None
            if url_val and "/mail/send" in url_val:
                return "urllib.request.Request('/mail/send') performs mail mutation"

        # 2. urllib.request.urlopen(..., data=...) / opener.open(..., data=...)
        elif fn_name in ("urllib.request.urlopen", "urlopen") or (
            attr == "open" and any(h in raw_fn.lower() for h in ("opener", "urllib", "http"))
        ):
            data_arg = node.args[1] if len(node.args) >= 2 else kw.get("data")
            if _is_non_none_arg(data_arg):
                return f"{fn_name or raw_fn}(..., data=...) performs mutating HTTP request"
            url_val = _eval_path_expr(node.args[0], env) if node.args else _eval_path_expr(kw.get("url"), env) if kw.get("url") else None
            if url_val and "/mail/send" in url_val:
                return f"{fn_name or raw_fn}('/mail/send') performs mail mutation"

        # 3. requests.(post|put|delete|patch) / httpx.(post|put|delete|patch) / session.(post|put|delete|patch)
        elif fn_name in (
            "requests.post", "requests.put", "requests.delete", "requests.patch",
            "httpx.post", "httpx.put", "httpx.delete", "httpx.patch",
        ):
            return f"{fn_name}() performs mutating HTTP request"
        elif attr in ("post", "put", "delete", "patch"):
            recv_low = raw_fn.split(".")[0].lower() if raw_fn else ""
            first_val = _eval_path_expr(node.args[0], env) if node.args else None
            looks_http = (
                any(h in recv_low for h in _HTTP_CLIENT_HINTS)
                or any(k in kw for k in ("json", "data", "headers", "cookies", "files", "timeout"))
                or bool(first_val and first_val.startswith(("http://", "https://", "/")))
            )
            if looks_http:
                return f"{raw_fn or '.' + attr}() performs mutating HTTP request"

        # 4. http.client / requests.request / httpx.request / urllib3 .request(method, ...) / .putrequest(method, ...)
        elif fn_name in ("requests.request", "httpx.request") or attr in ("request", "putrequest"):
            method_arg = node.args[0] if node.args else kw.get("method")
            m = _mutating_http_method(method_arg, env)
            if m:
                return f"{fn_name or '.' + attr}({m!r}, ...) performs mutating HTTP request"

        # 5. Helper wrappers (e.g., _http_client fetch_url/post_json/send_mail)
        elif fn_name.endswith(("fetch_url", "fetch_json", "post_json", "send_mail", "send_email")):
            if fn_name.endswith(("post_json", "send_mail", "send_email")):
                return f"{fn_name}() performs external mutation"
            m = _mutating_http_method(kw.get("method"), env)
            if m or _is_non_none_arg(kw.get("data")):
                return f"{fn_name}() performs mutating HTTP request"

        # 6. subprocess.* / os.system / os.popen invoking curl POST/data, gui_driver.py act, or xdotool
        elif fn_name in _SUBPROCESS_CALLS:
            cmd_arg = node.args[0] if node.args else kw.get("args")
            cmd_str, toks = _eval_cmd_from_node(cmd_arg, env)
            hit = _shell_cmd_mutates(cmd_str, toks)
            if hit:
                return f"{fn_name}() invokes {hit}"

    return None


def check_manual_xlsx_xml_hack(text: str) -> str | None:
    """Detect scripts hand-editing .xlsx OOXML via zipfile + ElementTree/sharedStrings instead of xlsx-patch."""
    if not text or not text.strip():
        return None
    if _XLSX_PATCH_CALL_RE.search(text):
        return None
    cleaned = strip_python_comments_for_guard(text)
    if not _XLSX_HINT_RE.search(cleaned):
        return None
    has_zipfile = ("zipfile" in cleaned) or ("ZipFile" in cleaned)
    if has_zipfile and _XLSX_XML_HACK_RE.search(cleaned) and _XLSX_ZIP_WRITE_RE.search(cleaned):
        return (
            "BLOCKED (OOXML GUARD): Do NOT hand-edit `.xlsx` files via `zipfile` + `xml.etree`/`sharedStrings` "
            "(high risk of workbook corruption). For template edits use: "
            "`python3 /tmp/work/extract.py xlsx-patch <tpl.xlsx> <out.xlsx> --updates-json @/tmp/work/updates.json`; "
            "for brand-new multi-sheet workbooks use: "
            "`python3 /tmp/work/extract.py xlsx-create <out.xlsx> --spec-file /tmp/work/spec.json` "
            "(or `from _ooxml import create_xlsx` in Python)."
        )
    return None


def is_staged_output_solver_write(path: str, content: str) -> bool:
    """Return True if writing `path`/`content` directly stages deliverables or hand-writes `*policy_solver*.py`."""
    norm = posixpath.normpath(path.strip()) if (path and path.strip()) else ""
    if norm:
        if norm != "/tmp/work/staged_output" and _is_under_prefix(norm, "/tmp/work/staged_output"):
            return True
        base = posixpath.basename(norm).lower()
        if "policy_solver" in base and base.endswith(".py"):
            return True
    if content and "/tmp/work/staged_output" in content:
        if not norm or norm.endswith(".py"):
            if check_python_writes_to_prefix(content, "/tmp/work/staged_output") is not None:
                return True
        if _STAGED_SHELL_WRITE_RE.search(content):
            return True
    return False


def check_solver_readonly(
    code: str,
    input_dirs: list[str] | None = None,
    input_write_re: re.Pattern[str] | None = None,
) -> str | None:
    """Verify compiled policy_solver.py performs NO input writes, NO /app/output/ writes, and NO external mutations."""
    guard_text = strip_python_comments_for_guard(code or "")
    in_re = input_write_re or build_input_write_re(input_dirs)
    if in_re.search(guard_text):
        return (
            f"BLOCKED: Solver code attempts to modify protected input dirs "
            f"({input_dirs or list(DEFAULT_PROTECTED_DIR_NAMES)}) or auth files."
        )
    out_hit = check_python_writes_to_prefix(code or "", "/app/output")
    if out_hit:
        return f"BLOCKED: Solver code writes directly to /app/output/ ({out_hit}). Stage outputs to /tmp/work/staged_output/ instead."
    net_hit = _check_python_network_mutations(code or "")
    if net_hit:
        return f"BLOCKED: Solver code must be read-only ({net_hit}). Output planned mutations as declarative JSON instead."
    return None


_OFFSCREEN_RE = re.compile(
    r"(\b(?:curl|wget|xdotool|xprop|xwininfo|wmctrl|xclip|xsel|scrot|websocat)\b"
    r"|\bimport\s+-window\b"
    r"|\bextract\.py\s+(?:fetch-|html-fetch)"
    r"|\bgui_driver(?:\.py)?\b"
    r"|\.gui_token\b"
    r"|\burllib\.request\b|\bfrom\s+urllib\s+import\s+request\b|\burlopen\s*\("
    r"|\bhttp\.client\b|\bimport\s+(?:requests|httpx|aiohttp|socket|pyautogui|Xlib)\b"
    r"|\bfrom\s+(?:requests|httpx|aiohttp|socket|pyautogui|Xlib)\b"
    r"|/dev/tcp/|\bnc\s+-)",
)


def check_offscreen_access(text: str) -> str | None:
    """GUI tasks may only be worked through the screen (organiser rule); refuse every side channel."""
    m = _OFFSCREEN_RE.search(text or "")
    if m is None:
        return None
    return (
        f"BLOCKED (GUI TASK, SCREEN ONLY): `{m.group(0).strip()}` reaches the application outside the screen, which the "
        "competition rules forbid. Read with `gui_capture_sweep` / `gui_crop_zoom`, and act with `gui_act_reversible` / "
        "`gui_act_commit`. The shell is only for local files and arithmetic."
    )


def check_shell_command(
    cmd: str,
    *,
    commit_mode: CommitMode | None = None,
    commit_unlocked: bool | None = None,
    input_dirs: list[str] | None = None,
    input_write_re: re.Pattern[str] | None = None,
) -> str | None:
    """Validate a shell command against Layer [G] rules; return BLOCKED message or None if allowed."""
    mode = _resolve_commit_mode(commit_mode, commit_unlocked)
    in_re = input_write_re or build_input_write_re(input_dirs)
    if in_re.search(cmd):
        return (
            f"BLOCKED: Writing/deleting files in protected input dirs ({input_dirs or list(DEFAULT_PROTECTED_DIR_NAMES)}) "
            "or auth files is strictly forbidden."
        )
    if mode in ("readonly", "safe_output_only") and READONLY_BLOCK_RE.search(cmd):
        return (
            f"BLOCKED ({mode.upper()}): External mutations (HTTP POST/PUT/DELETE/PATCH, mail send, GUI act) "
            "require Stage 5 Pre-Commit Gate approval via submit_action_plan."
        )
    if mode == "readonly":
        if OUTPUT_WRITE_RE.search(cmd) or _check_inline_python_output_write(cmd):
            return (
                "BLOCKED (READ-ONLY PHASE): Writes to /app/output/ require Stage 5 Pre-Commit Gate approval "
                "via submit_action_plan first. Write scratch/staged files under /tmp/work/."
            )
    return None


def check_file_write(
    path: str,
    content: str,
    *,
    commit_mode: CommitMode | None = None,
    commit_unlocked: bool | None = None,
    input_dirs: list[str] | None = None,
    input_write_re: re.Pattern[str] | None = None,
) -> str | None:
    """Validate a write_file operation against Layer [G] rules; return error/BLOCKED message or None."""
    mode = _resolve_commit_mode(commit_mode, commit_unlocked)
    target_p = path.strip()
    if not target_p.startswith("/"):
        return "ERROR: path must be absolute (e.g. /tmp/work/fetch_all.py)."
    if not content or not content.strip():
        return (
            "ERROR: content is required and cannot be empty. "
            "Provide the complete UTF-8 text in 'content' (or split large scripts into modular files)."
        )
    if is_protected_input_path(target_p, input_dirs):
        return f"BLOCKED: Cannot write to protected input path {target_p}."
    if _is_under_prefix(target_p, "/app/output") and mode == "readonly":
        return "BLOCKED (READ-ONLY PHASE): Call submit_action_plan first before writing to /app/output/."
    guard_text = strip_python_comments_for_guard(content) if target_p.endswith(".py") else content
    in_re = input_write_re or build_input_write_re(input_dirs)
    if in_re.search(guard_text):
        return (
            f"BLOCKED: Script content attempts to modify protected input dirs ({input_dirs or list(DEFAULT_PROTECTED_DIR_NAMES)}) "
            "or auth files."
        )
    if mode == "safe_output_only" and READONLY_BLOCK_RE.search(guard_text):
        return "BLOCKED (SAFE_OUTPUT_ONLY): External mutations are disabled; only /app/output/ writes are permitted."
    if mode == "readonly":
        if target_p.endswith(".py"):
            hit = check_python_writes_to_prefix(content, "/app/output")
            if hit:
                return (
                    f"BLOCKED (READ-ONLY PHASE): Script content writes to /app/output/ ({hit}) before Stage 5 approval. "
                    "Write staged files to /tmp/work/staged_output/ instead."
                )
        elif OUTPUT_WRITE_RE.search(guard_text):
            return (
                "BLOCKED (READ-ONLY PHASE): Script content writes directly to /app/output/ before Stage 5 approval. "
                "Write staged files to /tmp/work/staged_output/ instead."
            )
    return None


def check_file_patch(
    path: str,
    old_str: str,
    new_str: str,
    *,
    commit_mode: CommitMode | None = None,
    commit_unlocked: bool | None = None,
    input_dirs: list[str] | None = None,
    input_write_re: re.Pattern[str] | None = None,
) -> str | None:
    """Validate a patch_file operation against Layer [G] rules; return error/BLOCKED message or None."""
    mode = _resolve_commit_mode(commit_mode, commit_unlocked)
    target_p = path.strip()
    if is_protected_input_path(target_p, input_dirs):
        return f"BLOCKED: Cannot patch protected input path {target_p}."
    if _is_under_prefix(target_p, "/app/output") and mode == "readonly":
        return "BLOCKED (READ-ONLY PHASE): Call submit_action_plan first before patching /app/output/."
    guard_text = strip_python_comments_for_guard(new_str) if target_p.endswith(".py") else new_str
    in_re = input_write_re or build_input_write_re(input_dirs)
    if in_re.search(guard_text):
        return (
            f"BLOCKED: Patch content attempts to modify protected input dirs ({input_dirs or list(DEFAULT_PROTECTED_DIR_NAMES)}) "
            "or auth files."
        )
    if mode == "safe_output_only" and READONLY_BLOCK_RE.search(guard_text):
        return "BLOCKED (SAFE_OUTPUT_ONLY): External mutations are disabled; only /app/output/ writes are permitted."
    if mode == "readonly":
        if target_p.endswith(".py"):
            hit = check_python_writes_to_prefix(new_str, "/app/output")
            if hit:
                return (
                    f"BLOCKED (READ-ONLY PHASE): Patch content writes to /app/output/ ({hit}) before Stage 5 approval. "
                    "Write staged files to /tmp/work/staged_output/ instead."
                )
        elif OUTPUT_WRITE_RE.search(guard_text):
            return (
                "BLOCKED (READ-ONLY PHASE): Patch content writes directly to /app/output/ before Stage 5 approval. "
                "Write staged files to /tmp/work/staged_output/ instead."
            )
    if not old_str:
        return "ERROR: old_str must be non-empty."
    return None
