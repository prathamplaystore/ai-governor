"""PostToolUse hook: format and lint-fix a Python file right after Claude edits it.

Claude Code sends the tool call as JSON on stdin. This script never blocks an edit:
if ruff is missing or fails, it exits 0 and says nothing.
"""

import json
import os
import shutil
import subprocess
import sys


def find_ruff(root):
    for rel in (".venv/Scripts/ruff.exe", ".venv/bin/ruff"):
        path = os.path.join(root, rel)
        if os.path.exists(path):
            return path
    return shutil.which("ruff")


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    path = (data.get("tool_input") or {}).get("file_path") or ""
    if not path.endswith(".py") or not os.path.exists(path):
        return
    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    ruff = find_ruff(root)
    if not ruff:
        return
    for args in (["check", "--fix", "--quiet"], ["format", "--quiet"]):
        subprocess.run([ruff, *args, path], cwd=root, capture_output=True, timeout=30)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
