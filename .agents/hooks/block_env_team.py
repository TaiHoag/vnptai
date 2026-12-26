#!/usr/bin/env python3
"""PreToolUse hook: chặn mọi lời gọi công cụ chạm tới nội dung tệp .env.team.

Cho phép: `test -f/-e .../.env.team` (chỉ kiểm tồn tại) và lệnh `track2 ...` đứng một mình
(không có ký tự nối/chuyển hướng shell). Tệp .env.team.example không bị chặn.
"""
import json
import re
import sys

SECRET = re.compile(r"env\.team(?!\.example)", re.IGNORECASE)
# Glob có thể khớp .env.team mà không ghi rõ tên, ví dụ `.env.*`, `.env.te*`, `env.t?am`
GLOB = re.compile(r"\.?env[^\s/]*[*?\[]", re.IGNORECASE)
KEY_NAME = re.compile(r"VNPTAI_API_KEY")
SHELL_META = re.compile(r"[;&|`$()<>\n]")
ALLOW_TEST = re.compile(r"^\s*(test\s+-[ef]|\[\s+-[ef])\s+[^\s;&|`$()<>]*\.env\.team\s*(\])?\s*$")
ALLOW_TRACK2 = re.compile(r"^\s*([\w./-]*/)?track2(\s|$)")


def decide(event: dict):
    call = event.get("toolCall") or {}
    name = call.get("name", "")
    args = call.get("args") or {}
    blob = json.dumps(args, ensure_ascii=False)

    if name == "run_command":
        cmd = str(args.get("CommandLine", ""))
        if not SHELL_META.search(cmd) and (ALLOW_TEST.match(cmd) or ALLOW_TRACK2.match(cmd)):
            return None
        if SECRET.search(cmd) or GLOB.search(cmd) or KEY_NAME.search(cmd):
            return "Lệnh này có thể đọc .env.team hoặc API key của đội; bị chặn theo quy tắc trong AGENTS.md/GEMINI.md."
        return None

    if SECRET.search(blob):
        return f"Công cụ `{name}` chạm tới .env.team; bị chặn theo quy tắc trong AGENTS.md/GEMINI.md. Hãy nhờ người dùng tự xem/sửa tệp."
    return None


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        print("{}")
        return
    reason = decide(event)
    print(json.dumps({"decision": "deny", "reason": reason} if reason else {}, ensure_ascii=False))


if __name__ == "__main__":
    main()
