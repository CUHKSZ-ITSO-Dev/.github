#!/usr/bin/env python3
"""从消费仓库源码生成权限消费清单（只读、确定性、无运行时依赖）。"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
GENERATOR = "permission-manifest@1"
SOURCE_SUFFIXES = {".go", ".ts", ".tsx", ".js", ".mjs"}
SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", ".playwright", "test-results", "playwright-report", "coverage", "testdata", "tests", "playwright", "testutil"}
SKIP_FILE_SUFFIXES = ("_test.go", ".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".d.ts")
MODEL_PLACEHOLDERS = {"chat": "product", "image": "modelID", "video": "modelID"}
ACTIONS = {"access", "view", "export", "process", "optionsManage", "GET", "POST", "PUT", "DELETE", "submit", "upload"}
KEY_SUFFIX_RE = re.compile(r"^[A-Za-z0-9_./{}-]+$")


def skip_path(path: Path, root: Path) -> bool:
    rel = path.relative_to(root)
    if any(part in SKIP_DIRS for part in rel.parts[:-1]):
        return True
    name = path.name
    if name.endswith(SKIP_FILE_SUFFIXES):
        return True
    if path.suffix not in SOURCE_SUFFIXES:
        return True
    return False


def literal_values(line: str):
    for match in re.finditer(r'"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|`([^`]*)`', line):
        value = next(group for group in match.groups() if group is not None)
        yield value.replace('\\"', '"').replace("\\'", "'")


def normalize_key(value: str, service: str, *, allow_bare: bool = False, allow_service_path: bool = False) -> tuple[str, str] | None:
    value = value.strip()
    if not value or any(ch.isspace() for ch in value):
        return None
    if value.startswith("/") or "://" in value or value.startswith("."):
        return None
    if not KEY_SUFFIX_RE.match(value):
        return None
    if value.startswith("model/"):
        parts = value.split("/")
        if len(parts) >= 3 and parts[1] in MODEL_PLACEHOLDERS and parts[2] == "":
            placeholder = MODEL_PLACEHOLDERS[parts[1]]
            return "template", f"model/{parts[1]}/{{{placeholder}}}#access"
        if len(parts) < 3 or parts[1] not in MODEL_PLACEHOLDERS:
            return None
        if "#" in value:
            return "exact", value
        if "{" in value:
            return "template", f"{value}#access"
        return "exact", f"{value}#access"
    if value.startswith(("feature/", "agent/", "skill/", "telemetry/")):
        if value == "agent/campus/assistant/":
            return "template", "agent/campus/assistant/{name}#access"
        if value == "skill/":
            return "template", "skill/{skillID}#access"
        if value.endswith("/"):
            return "prefix", value
        if "#" in value:
            _, _, act = value.partition("#")
            if act and (act in ACTIONS or act[0].islower()):
                return "exact", value
            return None
        return "exact", f"{value}#access"
    if allow_service_path and service and value.startswith(service + "/") and value.count("/") >= 2:
        if "#" in value:
            return "exact", value
        return "exact", f"{value}#access"
    if allow_bare and re.fullmatch(r"[a-z][a-z0-9-]*(?:/[a-z0-9-]+)*", value):
        return "exact", f"{value}#access"
    return None


def split_args(raw: str) -> list[str]:
    args, buf, depth, quote = [], [], 0, ""
    for ch in raw:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'`":
            quote = ch
            buf.append(ch)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    if buf:
        args.append("".join(buf).strip())
    return args


def resolve_arg(expr: str, constants: dict[str, str]) -> str | None:
    expr = expr.strip()
    for quote in ("\"", "'", "`"):
        if expr.startswith(quote) and expr.endswith(quote) and len(expr) >= 2:
            return expr[1:-1]
    if expr in constants:
        return constants[expr]
    if "." in expr:
        tail = expr.rsplit(".", 1)[-1]
        if tail in constants:
            return constants[tail]
    # simple literal concatenation such as "model/" + svc
    parts = [p.strip() for p in expr.split("+")]
    if len(parts) > 1:
        resolved = []
        for part in parts:
            if part.startswith(("\"", "'", "`")) and part.endswith(("\"", "'", "`")):
                resolved.append(part[1:-1])
            elif part in constants:
                resolved.append(constants[part])
            elif "." in part and part.rsplit(".", 1)[-1] in constants:
                resolved.append(constants[part.rsplit(".", 1)[-1]])
            else:
                return None
        return "".join(resolved)
    return None


class Manifest:
    def __init__(self, repo: str, service: str):
        self.repo = repo
        self.service = service
        self.entries: dict[tuple[str, str], dict] = {}

    def add(self, kind: str, pattern: str, path: str, ref: str | None = None):
        if not pattern:
            return
        key = (kind, pattern)
        evidence = {"path": path}
        if ref:
            evidence["ref"] = ref
        candidate = {
            "match": {"kind": kind, "pattern": pattern},
            "evidence": evidence,
        }
        existing = self.entries.get(key)
        if existing is None:
            self.entries[key] = candidate
            return
        # 优先使用常量/声明文件的证据，保持清单稳定。
        old_path = existing["evidence"]["path"]
        if (path.endswith("/consts/feature.go") or "ApplicationPermissionContext" in path or "permkey/catalog.go" in path) and old_path != path:
            self.entries[key] = candidate
        elif old_path == path and candidate["evidence"].get("ref", "") < existing["evidence"].get("ref", ""):
            self.entries[key] = candidate

    def output(self) -> dict:
        entries = sorted(self.entries.values(), key=lambda e: (e["match"]["kind"], e["match"]["pattern"], e["evidence"]["path"], e["evidence"].get("ref", "")))
        return {
            "schemaVersion": SCHEMA_VERSION,
            "repo": self.repo,
            "service": self.service,
            "generatedBy": GENERATOR,
            "entries": entries,
        }


def scan_file(root: Path, path: Path, manifest: Manifest, service: str, global_constants: dict[str, str]):
    rel = path.relative_to(root).as_posix()
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    constants: dict[str, str] = dict(global_constants)
    if path.suffix == ".go":
        for line in lines:
            m = re.match(r'^\s*(?:const\s+|var\s+)?([A-Za-z_]\w*)\s*(?:[A-Za-z0-9_.\[\]]+)?\s*=\s*"([^"]+)"', line)
            if m:
                constants[m.group(1)] = m.group(2)
        for _ in range(4):
            changed = False
            for line in lines:
                m = re.match(r'^\s*(?:const\s+|var\s+)?([A-Za-z_]\w*)\s*(?:[A-Za-z0-9_.\[\]]+)?\s*=\s*([A-Za-z_][A-Za-z0-9_.]*)\s*$', line)
                if not m:
                    continue
                rhs = m.group(2)
                resolved = resolve_arg(rhs, constants)
                if resolved and constants.get(m.group(1)) != resolved:
                    constants[m.group(1)] = resolved
                    changed = True
            if not changed:
                break
        # poolFeatureIDs 这类显式能力列表
        joined = "\n".join(lines)
        for block in re.findall(r'poolFeatureIDs\s*:?=\s*\[\]string\s*\{(.*?)\}', joined, flags=re.S):
            for value in literal_values(block):
                normalized = normalize_key(value, service, allow_bare=True)
                if normalized:
                    manifest.add(normalized[0], normalized[1], rel, "poolFeatureIDs")
            for ident in re.findall(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?', block):
                resolved = resolve_arg(ident, constants)
                if not resolved:
                    continue
                normalized = normalize_key(resolved, service, allow_bare=True)
                if normalized:
                    manifest.add(normalized[0], normalized[1], rel, "poolFeatureIDs")

    for line in lines:
        stripped = line.strip()
        if stripped.startswith(("//", "#", "*", "/*")):
            continue
        for value in literal_values(line):
            normalized = normalize_key(value, service)
            if normalized:
                manifest.add(normalized[0], normalized[1], rel)

    if path.suffix == ".go" and not (rel.startswith("api/") or rel.startswith("uniauth-gf/api/")):
        joined = "\n".join(lines)
        # 权限调用点：优先按签名解析常量/字面量参数，未解析值不伪造。
        for match in re.finditer(r'\b(CheckPermission|PrecheckFeature|PreCheckFeature|PrecheckModel|Precheck|PreCheck|FeatureAllowed|OpenPreCheckOneStop|precheckFeature|precheckFeatureWithBalance|Enforce)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)', joined, flags=re.S):
            line_start = joined.rfind("\n", 0, match.start()) + 1
            if "func " in joined[line_start:match.start()]:
                continue
            fn, raw = match.group(1), match.group(2)
            args = [resolve_arg(arg, constants) for arg in split_args(raw)]
            obj = act = None
            if fn == "CheckPermission":
                obj, act = args[2] if len(args) > 2 else None, args[3] if len(args) > 3 else None
            elif fn == "Enforce":
                obj, act = args[1] if len(args) > 1 else None, args[2] if len(args) > 2 else None
            elif fn == "PreCheck":
                obj, act = args[3] if len(args) > 3 else None, args[4] if len(args) > 4 else None
            elif fn == "OpenPreCheckOneStop":
                manifest.add("template", "model/chat/{product}#access", rel, fn)
                if service == "open-platform":
                    manifest.add("exact", "open#access", rel, fn)
                continue
            elif fn == "PrecheckModel":
                prefix = args[2] if len(args) > 2 else None
                act = args[4] if len(args) > 4 else None
                if prefix and act:
                    manifest.add("template", f"{prefix}{{modelID}}#{act}", rel, fn)
                continue
            elif fn in ("precheckFeature", "precheckFeatureWithBalance"):
                obj, act = args[1] if len(args) > 1 else None, "access"
            elif fn == "FeatureAllowed":
                obj, act = args[2] if len(args) > 2 else None, "access"
            else:
                obj, act = args[2] if len(args) > 2 else None, args[3] if len(args) > 3 else None
            if obj and act and act in ACTIONS:
                normalized = normalize_key(obj, service, allow_bare=True, allow_service_path=True)
                if normalized:
                    manifest.add("exact", f"{normalized[1].split('#')[0]}#{act}", rel, fn)
        if service == "chat":
            for line in lines:
                stripped = line.strip()
                if stripped.startswith("//"):
                    continue
                if "/auth/chat/oneStop" in line:
                    manifest.add("template", "model/chat/{product}#access", rel, "chatOneStop")
                    break
    if path.suffix in {".ts", ".tsx"} and "export const FEATURE_IDS" in "\n".join(lines):
        joined = "\n".join(lines)
        m = re.search(r'export\s+const\s+FEATURE_IDS\s*=\s*\[(.*?)\]', joined, flags=re.S)
        if m:
            for value in literal_values(m.group(1)):
                normalized = normalize_key(value, service, allow_bare=True)
                if normalized:
                    manifest.add(normalized[0], normalized[1], rel, "FEATURE_IDS")


def load_service_list(path: Path) -> list[str]:
    values = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            values.append(line)
    return values


def build_manifest(root: Path, repo: str, service: str, services_file: str = "") -> dict:
    manifest = Manifest(repo, service)
    global_constants: dict[str, str] = {}
    paths = [path for path in sorted(root.rglob("*")) if path.is_file() and not skip_path(path, root)]
    for path in paths:
        rel = path.relative_to(root).as_posix()
        if path.suffix != ".go" or rel.startswith("api/") or rel.startswith("uniauth-gf/api/"):
            continue
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r'^\s*(?:const\s+|var\s+)?([A-Za-z_]\w*)\s*(?:[A-Za-z0-9_.\[\]]+)?\s*=\s*"([^"]+)"', line)
            if m:
                global_constants[m.group(1)] = m.group(2)
    for path in paths:
        if path.name in {"permission-consumers.json"}:
            continue
        scan_file(root, path, manifest, service, global_constants)
    # UniAuth 自身控制台权限目录：常量定义与实际路由器权限使用
    if services_file:
        extra_path = root / services_file
        if not extra_path.is_file():
            raise SystemExit(f"服务清单文件不存在: {services_file}")
        rel = extra_path.relative_to(root).as_posix()
        for name in load_service_list(extra_path):
            normalized = normalize_key(name, service, allow_bare=True)
            if not normalized:
                raise SystemExit(f"服务清单中的服务名无效: {name}")
            manifest.add(normalized[0], normalized[1], rel, "config service")
    # UniAuth 自身：路由权限由路由守卫按 obj#act 判定，全部以 / 开头。
    if repo == "UniAuth":
        manifest.add("prefix", "/", "uniauth-gf/internal/middlewares/auth_global.go", "route authorization")
        catalog = root / "uniauth-gf/internal/console/permkey/catalog.go"
        if catalog.is_file():
            rel = catalog.relative_to(root).as_posix()
            text = catalog.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r'^\s*[A-Za-z_]\w*\s+Key\s*=\s*"([^"]+)"', text, flags=re.M):
                manifest.add("exact", m.group(1), rel)
    return manifest.output()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--repo", default="")
    parser.add_argument("--service", default="")
    parser.add_argument("--repository", default="", help="按 GITHUB_REPOSITORY 查找集中登记的仓库配置")
    parser.add_argument("--output", default="")
    parser.add_argument("--services-file", default="")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    repo, service, output_name, services_file = args.repo, args.service, args.output, args.services_file
    if not repo or not service:
        repository = args.repository or os.environ.get("GITHUB_REPOSITORY", "")
        mappings = json.loads(Path(__file__).with_name("repositories.json").read_text(encoding="utf-8"))
        config = next((item for key, item in mappings.items() if key.casefold() == repository.casefold()), None)
        if config is None:
            if args.repository:
                print(f"跳过未登记权限消费清单的仓库: {repository}")
                return 0
            print("必须提供 --repo/--service 或 --repository", file=sys.stderr)
            return 2
        repo = repo or config.get("repo", "")
        service = service or config.get("service", "")
        output_name = output_name or config.get("output", "permission-consumers.json")
        services_file = services_file or config.get("services-file", "")
    output_name = output_name or "permission-consumers.json"
    output = Path(output_name)
    if not output.is_absolute():
        output = root / output
    rendered = json.dumps(build_manifest(root, repo, service, services_file), ensure_ascii=False, indent=2) + "\n"
    if args.check:
        if not output.exists():
            print(f"::error::{args.output} 不存在，请运行 permission-manifest 生成", file=sys.stderr)
            return 1
        current = output.read_text(encoding="utf-8")
        if current != rendered:
            print(f"::error::{args.output} 与源码自动生成结果不一致，请更新生成清单", file=sys.stderr)
            return 1
        print(f"{args.output} 与源码一致")
        return 0
    output.write_text(rendered, encoding="utf-8")
    print(f"已生成 {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
