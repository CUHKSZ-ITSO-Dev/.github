#!/usr/bin/env python3
"""阻止业务仓库新增或改写独立 CI 逻辑；共享编排只能放在 .github。"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

INLINE_PATTERNS = (
    re.compile(r'^\s*steps\s*:', re.M),
    re.compile(r'^\s*run\s*:', re.M),
    re.compile(r'^\s*shell\s*:', re.M),
)
SHARED_WORKFLOW = "CUHKSZ-ITSO-Dev/.github/.github/workflows/"


def validate(path: Path, repo: str) -> list[str]:
    rel = path.as_posix()
    text = path.read_text(encoding="utf-8", errors="ignore")
    errors = []
    if not (rel == ".github/workflows/ci.yml" or rel.endswith("/.github/workflows/ci.yml")):
        errors.append(f"{rel}: 业务仓库只能保留唯一入口 .github/workflows/ci.yml")
    if any(pattern.search(text) for pattern in INLINE_PATTERNS):
        errors.append(f"{rel}: 业务仓库工作流不得包含 steps/run/shell；请把逻辑迁入 .github 共享工作流")
    for match in re.finditer(r'^\s*uses\s*:\s*(\S+)', text, re.M):
        target = match.group(1).strip('"\'')
        if not target.startswith(SHARED_WORKFLOW):
            errors.append(f"{rel}: 只允许 uses: {SHARED_WORKFLOW} 下的共享工作流，禁止直接引用 {target}")
    if not re.search(r'^\s*uses\s*:\s*' + re.escape(SHARED_WORKFLOW), text, re.M):
        errors.append(f"{rel}: 业务仓库工作流必须调用 .github 共享工作流")
    return errors


def main() -> int:
    files_json = os.environ.get("FILES_JSON", "")
    if not files_json:
        return 0
    paths = json.loads(Path(files_json).read_text(encoding="utf-8"))
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if repo == "CUHKSZ-ITSO-Dev/.github":
        return 0
    errors = []
    seen: set[Path] = set()
    candidates = []
    workflows_dir = Path(".github/workflows")
    if workflows_dir.is_dir():
        candidates.extend(sorted(p for p in workflows_dir.iterdir() if p.is_file() and p.suffix in {".yml", ".yaml"}))
    for path_str in paths:
        path = Path(path_str)
        if path.exists() and (path.as_posix().startswith(".github/workflows/") or "/.github/workflows/" in path.as_posix()):
            candidates.append(path)
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        errors.extend(validate(path, repo))
    if errors:
        print("\n".join(f"::error::{error}" for error in errors), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
