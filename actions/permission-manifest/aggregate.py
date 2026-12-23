#!/usr/bin/env python3
"""把各消费仓库生成的 permission-consumers.json 汇总为 UniAuth 内嵌快照。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCHEMA_VERSION = 1
KINDS = {"exact", "template", "prefix"}


def load_manifest(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"读取权限消费清单失败 {path}: {exc}") from exc
    if data.get("schemaVersion") != SCHEMA_VERSION:
        raise SystemExit(f"不支持的权限消费清单版本 {path}: {data.get('schemaVersion')}")
    repo = str(data.get("repo") or "").strip()
    service = str(data.get("service") or "").strip()
    entries = data.get("entries")
    if not repo or not service or not isinstance(entries, list):
        raise SystemExit(f"权限消费清单缺少 repo/service/entries: {path}")
    consumers = []
    seen = set()
    for entry in entries:
        match = entry.get("match") or {}
        evidence = entry.get("evidence") or {}
        kind = match.get("kind")
        pattern = str(match.get("pattern") or "").strip()
        ev_path = str(evidence.get("path") or "").strip()
        if kind not in KINDS or not pattern or not ev_path:
            raise SystemExit(f"权限消费条目无效 {path}: {entry}")
        key = (repo, service, kind, pattern)
        if key in seen:
            raise SystemExit(f"权限消费条目重复 {path}: {key}")
        seen.add(key)
        consumer = {
            "repo": repo,
            "service": service,
            "match": {"kind": kind, "pattern": pattern},
            "evidence": {"path": ev_path},
        }
        ref = str(evidence.get("ref") or "").strip()
        if ref:
            consumer["evidence"]["ref"] = ref
        consumers.append(consumer)
    return {"repo": repo, "service": service, "consumers": consumers}


def build_snapshot(paths: list[Path]) -> dict:
    consumers = []
    for path in paths:
        consumers.extend(load_manifest(path)["consumers"])
    consumers.sort(key=lambda c: (
        c["repo"], c["service"], c["match"]["kind"], c["match"]["pattern"],
        c["evidence"]["path"], c["evidence"].get("ref", ""),
    ))
    return {"version": 1, "consumers": consumers}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", action="append", required=True, help="消费仓库清单路径，可重复")
    parser.add_argument("--output", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    paths = [Path(item) for item in args.manifest]
    output = Path(args.output)
    rendered = json.dumps(build_snapshot(paths), ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if not output.exists():
            print(f"::error::{output} 不存在，请汇总消费清单", file=sys.stderr)
            return 1
        if output.read_text(encoding="utf-8") != rendered:
            print(f"::error::{output} 与各仓库权限消费清单不一致，请重新汇总", file=sys.stderr)
            return 1
        print(f"{output} 与各仓库权限消费清单一致")
        return 0
    output.write_text(rendered, encoding="utf-8")
    print(f"已汇总 {len(paths)} 份清单到 {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
