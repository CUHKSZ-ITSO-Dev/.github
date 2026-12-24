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
# 入口不得用 job 级 if 按事件跳过：GitHub 仍会生成 skipped 检查，且 skipped 会被 required check 视为通过。
JOB_IF_PATTERN = re.compile(r'^\s+if\s*:', re.M)
EDITED_TYPES_PATTERN = re.compile(r'^\s*types\s*:.*\bedited\b', re.M)
EDITED_FLOW_PATTERN = re.compile(r'pull_request\s*:\s*\{[^\n}]*\bedited\b')
EVENT_ACTION_PATTERN = re.compile(r'github\.event\.action\b')
SHARED_WORKFLOW = "CUHKSZ-ITSO-Dev/.github/.github/workflows/"
RELEASE_WORKFLOW_REFERENCES = ("release-service.yml", "release-uniauth.yml", "release-sandbox.yml")


def parse_on_triggers(text: str) -> tuple[set[str], bool]:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r'^(?:on|"on"|\'on\'):\s*(.*)$', line)
        if not match:
            continue
        inline = match.group(1).split('#', 1)[0].strip()
        if inline:
            if inline.startswith('['):
                items = inline.strip('[]').split(',')
                triggers = {item.strip().strip('"\'') for item in items if item.strip()}
                return triggers, bool(re.search(r'\btags\s*:', inline))
            if inline.startswith('{'):
                triggers = set(re.findall(r'(?:^|[,{\s])([A-Za-z_][\w-]*)\s*:', inline))
                return triggers, bool(re.search(r'\btags\s*:', inline))
            return {inline.strip('"\'')}, False
        block = []
        for following in lines[index + 1:]:
            if not following.strip() or following.lstrip().startswith('#'):
                block.append(following)
                continue
            if not following[0].isspace():
                break
            block.append(following)
        content = [item for item in block if item.strip() and not item.lstrip().startswith('#')]
        if not content:
            return set(), False
        min_indent = min(len(item) - len(item.lstrip()) for item in content)
        triggers: set[str] = set()
        push_tags = False
        in_push = False
        for item in block:
            stripped = item.strip()
            if not stripped or stripped.startswith('#'):
                continue
            indent = len(item) - len(item.lstrip())
            if indent == min_indent:
                key_match = re.match(r'^["\']?([A-Za-z_][\w-]*)["\']?\s*:(.*)$', stripped)
                if key_match:
                    key = key_match.group(1)
                    triggers.add(key)
                    in_push = key == 'push'
                    if in_push and re.search(r'\btags\s*:', key_match.group(2)):
                        push_tags = True
                else:
                    in_push = False
                continue
            if in_push and re.match(r'^tags\s*:', stripped):
                push_tags = True
        return triggers, push_tags
    return set(), False


def validate(path: Path, repo: str) -> list[str]:
    rel = path.as_posix()
    text = path.read_text(encoding="utf-8", errors="ignore")
    errors = []
    if JOB_IF_PATTERN.search(text):
        errors.append(f"{rel}: 入口不得使用 job 级 if 按事件跳过；请按触发事件拆分入口")
    if EDITED_TYPES_PATTERN.search(text) or EDITED_FLOW_PATTERN.search(text):
        errors.append(f"{rel}: PR 入口不得监听 edited；共享检查不读取 PR 标题或描述")
    if EVENT_ACTION_PATTERN.search(text):
        errors.append(f"{rel}: 入口不得引用 github.event.action")
    if any(pattern.search(text) for pattern in INLINE_PATTERNS):
        errors.append(f"{rel}: 业务仓库工作流不得包含 steps/run/shell；请把逻辑迁入 .github 共享工作流")
    for match in re.finditer(r'^\s*uses\s*:\s*(\S+)', text, re.M):
        target = match.group(1).strip('"\'')
        if not target.startswith(SHARED_WORKFLOW):
            errors.append(f"{rel}: 只允许 uses: {SHARED_WORKFLOW} 下的共享工作流，禁止直接引用 {target}")
    if not re.search(r'^\s*uses\s*:\s*' + re.escape(SHARED_WORKFLOW), text, re.M):
        errors.append(f"{rel}: 业务仓库工作流必须调用 .github 共享工作流")
    if any(reference in text for reference in RELEASE_WORKFLOW_REFERENCES):
        triggers, push_tags = parse_on_triggers(text)
        if "release" in triggers:
            errors.append(
                f"{rel}: 发布 workflow 不能监听 release 事件"
                "（draft 不触发 created，published 后 asset 不可变）；请使用 workflow_dispatch"
            )
        if push_tags:
            errors.append(f"{rel}: 发布 workflow 不能通过 push tags 触发；请使用 workflow_dispatch")
        if "workflow_dispatch" not in triggers:
            errors.append(f"{rel}: 发布 workflow 必须保留 workflow_dispatch 触发")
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
