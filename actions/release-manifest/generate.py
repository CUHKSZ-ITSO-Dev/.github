#!/usr/bin/env python3
"""Generate release-manifest.json for a service GitHub Release."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
VERSION_RE = re.compile(r"^v\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
TARK_RE = re.compile(r"(?:CUHKSZ-ITSO-Dev/)?Tark#(\d+)")


def fail(message: str) -> None:
    print(f"::error::{message}", file=sys.stderr)
    raise SystemExit(1)


def normalize_images(raw: str, version: str) -> dict:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        fail(f"images-json 不是合法 JSON: {exc}")
    if not isinstance(data, dict) or not data:
        fail("images-json 必须是非空对象")
    result = {}
    for name, item in data.items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            fail(f"非法镜像名: {name}")
        if not isinstance(item, dict):
            fail(f"镜像 {name} 必须是对象")
        repository = str(item.get("repository", "")).strip()
        tag = str(item.get("tag", "")).strip()
        digest = str(item.get("digest", "")).strip()
        if not repository.startswith("ghcr.io/cuhksz-itso-dev/"):
            fail(f"镜像 {name} 仓库不在受控 GHCR 命名空间: {repository}")
        if tag != version:
            fail(f"镜像 {name} 标签 {tag} 与发布版本 {version} 不一致")
        if not DIGEST_RE.fullmatch(digest):
            fail(f"镜像 {name} digest 非法: {digest}")
        image = f"{repository}:{tag}@{digest}"
        declared = str(item.get("image", "")).strip()
        if declared and declared != image:
            fail(f"镜像 {name} image 字段与 repository/tag/digest 不一致")
        result[name] = {
            "repository": repository,
            "tag": tag,
            "digest": digest,
            "image": image,
        }
    return result


def read_migrations(root: Path, commit: str, directory: str) -> dict | None:
    if not directory:
        return None
    proc = subprocess.run(
        ["git", "-C", str(root), "ls-tree", "-r", commit, "--", directory],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(f"读取迁移目录失败: {proc.stderr.strip()}")
    entries = []
    for line in proc.stdout.splitlines():
        if not line:
            continue
        meta, sep, path = line.partition("\t")
        if not sep:
            fail(f"无法解析 git ls-tree 行: {line}")
        parts = meta.split()
        if len(parts) < 3 or parts[1] != "blob":
            fail(f"迁移路径不是 blob: {line}")
        entries.append((path, parts[2]))

    sql_files = {}
    sql_targets = []
    python_files = {}
    python_targets = []
    for path, blob in entries:
        name = Path(path).name
        sql_match = re.fullmatch(r"([0-9]{6,})_.*\.sql", name)
        if sql_match:
            sql_files[path] = blob
            sql_targets.append(int(sql_match.group(1)))
            continue
        py_match = re.fullmatch(r"([0-9]+)_.*\.py", name)
        if py_match:
            python_files[path] = blob
            python_targets.append((int(py_match.group(1)), path))

    if sql_files:
        return {
            "directory": directory,
            "targetVersion": str(max(sql_targets)),
            "files": dict(sorted(sql_files.items())),
        }
    if not python_files:
        fail(f"迁移目录为空或没有可识别迁移文件: {directory}")
    if not python_targets:
        fail(f"迁移目录缺少编号前缀文件: {directory}")
    _, latest_path = max(python_targets)
    proc = subprocess.run(
        ["git", "-C", str(root), "show", f"{commit}:{latest_path}"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(f"读取 Python 迁移失败: {proc.stderr.strip()}")
    revision = re.search(r'^revision\s*=\s*["\']([^"\']+)["\']', proc.stdout, re.MULTILINE)
    if not revision:
        fail(f"Python 迁移缺少 revision: {latest_path}")
    return {
        "directory": directory,
        "targetVersion": revision.group(1),
        "files": dict(sorted(python_files.items())),
    }


def read_git_file(root: Path, commit: str, path: str) -> bytes | None:
    proc = subprocess.run(
        ["git", "-C", str(root), "show", f"{commit}:{path}"],
        check=False,
        capture_output=True,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def flatten_config(value: object, prefix: str = "") -> dict:
    if not isinstance(value, dict):
        fail(f"配置节点必须是映射: {prefix or '<root>'}")
    result = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key:
            fail(f"配置键非法: {prefix or '<root>'}")
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(item, dict):
            result.update(flatten_config(item, path))
        else:
            result[path] = item
    return result


def config_type_matches(value: object, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "list":
        return isinstance(value, list)
    if expected == "map":
        return isinstance(value, dict)
    return False


def validate_config_value(fields: dict, path: str, value: object) -> None:
    field = fields.get(path)
    if not isinstance(field, dict):
        fail(f"配置字段未在 schema 声明: {path}")
    if field.get("secret") is True:
        fail(f"非敏感配置不能声明 secret 字段: {path}")
    expected = field.get("type")
    if expected not in {"string", "integer", "number", "boolean", "list", "map"}:
        fail(f"schema 字段类型非法: {path}")
    if not config_type_matches(value, expected):
        fail(f"配置字段类型不匹配: {path} 期望 {expected}")


def parse_config_map(raw: bytes, label: str) -> dict:
    try:
        value = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        fail(f"读取配置失败 {label}: {exc}")
    if value is None:
        return {}
    if not isinstance(value, dict):
        fail(f"配置根节点必须是映射: {label}")
    return value


def merge_config_maps(base: dict, overlay: dict) -> dict:
    result = json.loads(json.dumps(base))
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_config_maps(result[key], value)
        else:
            result[key] = value
    return result


def reject_feature_flag_config(root: Path, commit: str) -> None:
    proc = subprocess.run(
        ["git", "-C", str(root), "ls-tree", "-r", "--name-only", commit, "--", "config/features"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(f"检查 feature flag 目录失败: {proc.stderr.strip()}")
    paths = [line for line in proc.stdout.splitlines() if line]
    if paths:
        fail(f"业务仓库不得包含 feature flag 配置: {', '.join(paths[:5])}")


def read_config_contract(root: Path, commit: str) -> dict | None:
    config_root = "config/app"
    schema_raw = read_git_file(root, commit, f"{config_root}/schema.yaml")
    if schema_raw is None:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "--name-only", commit, "--", config_root],
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            fail(f"检查配置契约目录失败: {proc.stderr.strip()}")
        if proc.stdout.strip():
            fail(f"{config_root} 存在但缺少 schema.yaml")
        return None
    schema = parse_config_map(schema_raw, f"{config_root}/schema.yaml")
    if schema.get("schemaVersion") != 1:
        fail("config/app/schema.yaml schemaVersion 必须为 1")
    fields = schema.get("fields")
    if not isinstance(fields, dict) or not fields:
        fail("config/app/schema.yaml 缺少 fields")
    for path, field in fields.items():
        if not isinstance(path, str) or not isinstance(field, dict):
            fail(f"config/app/schema.yaml 字段定义非法: {path}")
        if field.get("secret") is True:
            fail(f"非敏感配置不能声明 secret 字段: {path}")
        if field.get("type") not in {"string", "integer", "number", "boolean", "list", "map"}:
            fail(f"config/app/schema.yaml 字段类型非法: {path}")
    defaults_raw = read_git_file(root, commit, f"{config_root}/defaults.yaml")
    if defaults_raw is None:
        fail("config/app/defaults.yaml 缺失")
    defaults = parse_config_map(defaults_raw, f"{config_root}/defaults.yaml")
    flat_defaults = flatten_config(defaults)
    for path, value in flat_defaults.items():
        validate_config_value(fields, path, value)
    missing = sorted(set(fields) - set(flat_defaults))
    if missing:
        fail(f"config/app/defaults.yaml 缺少字段: {', '.join(missing)}")
    environments = {}
    for environment in ("dev", "uat", "prod"):
        raw = read_git_file(root, commit, f"{config_root}/environments/{environment}.yaml")
        if raw is None:
            fail(f"config/app/environments/{environment}.yaml 缺失")
        overlay = parse_config_map(raw, f"{config_root}/environments/{environment}.yaml")
        for path, value in flatten_config(overlay).items():
            validate_config_value(fields, path, value)
        resolved = merge_config_maps(defaults, overlay)
        for path, value in flatten_config(resolved).items():
            validate_config_value(fields, path, value)
        missing = sorted(set(fields) - set(flatten_config(resolved)))
        if missing:
            fail(f"config/app/environments/{environment}.yaml 合并后缺少字段: {', '.join(missing)}")
        environments[environment] = resolved
    payload = {
        "schemaVersion": 1,
        "root": config_root,
        "schema": schema,
        "defaults": defaults,
        "environments": environments,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return payload


def github_get(path: str, token: str) -> object | None:
    if not token:
        return None
    base = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    request = urllib.request.Request(
        f"{base}{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "release-manifest-action",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"warning: GitHub API 查询失败 {path}: {exc}", file=sys.stderr)
        return None


def stable_version_key(tag: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag)
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def lookup_rollback(repository: str, version: str, token: str) -> str | None:
    current = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)(?:[-+].*)?", version)
    if not current:
        return None
    current_key = tuple(int(part) for part in current.groups())
    tags = github_get(f"/repos/{repository}/tags?per_page=100", token)
    if isinstance(tags, list):
        candidates = []
        for item in tags:
            if not isinstance(item, dict):
                continue
            tag = str(item.get("name", "")).strip()
            key = stable_version_key(tag)
            if key is not None and key < current_key:
                candidates.append((key, tag))
        if candidates:
            return max(candidates)[1]
    releases = github_get(f"/repos/{repository}/releases?per_page=100", token)
    if not isinstance(releases, list):
        return None
    candidates = []
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        tag = str(release.get("tag_name", "")).strip()
        key = stable_version_key(tag)
        if key is not None and key < current_key:
            candidates.append((key, tag))
    if not candidates:
        return None
    return max(candidates)[1]


def lookup_tark(repository: str, version: str, token: str) -> str | None:
    release = github_get(f"/repos/{repository}/releases/tags/{version}", token)
    if not isinstance(release, dict):
        return None
    match = TARK_RE.search(str(release.get("body", "")))
    if not match:
        return None
    return f"CUHKSZ-ITSO-Dev/Tark#{match.group(1)}"


def validate_manifest(manifest: dict) -> None:
    if "features" in manifest:
        fail("release-manifest.json 不得包含 features")
    config = manifest.get("config")
    if config is None:
        return
    if not isinstance(config, dict):
        fail("release-manifest.json 的 config 必须是对象")
    for key in ("schema", "defaults", "environments", "sha256"):
        if key not in config:
            fail(f"release-manifest.json 的 config 缺少 {key}")
    if not isinstance(config.get("schema"), dict):
        fail("release-manifest.json 的 config.schema 必须是对象")
    if not isinstance(config.get("defaults"), dict):
        fail("release-manifest.json 的 config.defaults 必须是对象")
    environments = config.get("environments")
    if not isinstance(environments, dict) or set(environments) != {"dev", "uat", "prod"}:
        fail("release-manifest.json 的 config.environments 必须包含 dev/uat/prod")
    if not re.fullmatch(r"[0-9a-f]{64}", str(config.get("sha256", ""))):
        fail("release-manifest.json 的 config.sha256 非法")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=os.environ.get("OUTPUT", "release-manifest.json"))
    parser.add_argument("--repo-root", default=".")
    args = parser.parse_args()

    service = os.environ.get("SERVICE", "").strip()
    version = os.environ.get("VERSION", "").strip()
    commit = os.environ.get("COMMIT", "").strip()
    migration_directory = os.environ.get("MIGRATION_DIRECTORY", "").strip()
    repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    token = os.environ.get("GH_TOKEN", "").strip()

    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", service):
        fail(f"service 非法: {service}")
    if not VERSION_RE.fullmatch(version):
        fail(f"version 不是 SemVer tag: {version}")
    if not COMMIT_RE.fullmatch(commit):
        fail(f"commit 不是完整 SHA: {commit}")
    images = normalize_images(os.environ.get("IMAGES_JSON", ""), version)
    rollback = os.environ.get("ROLLBACK_VERSION", "").strip() or None
    if rollback is None and repository:
        rollback = lookup_rollback(repository, version, token)
    tark = os.environ.get("TARK_REQUIREMENT", "").strip() or None
    if tark is None and repository:
        tark = lookup_tark(repository, version, token)

    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    run_attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1").strip() or "1"
    ci_run = None
    release_url = None
    if repository:
        release_url = f"{server}/{repository}/releases/tag/{version}"
        if run_id:
            ci_run = f"{server}/{repository}/actions/runs/{run_id}"
            if run_attempt != "1":
                ci_run += f"/attempts/{run_attempt}"

    manifest = {
        "schemaVersion": 1,
        "service": service,
        "version": version,
        "commit": commit,
        "releaseUrl": release_url,
        "ciRun": ci_run,
        "tarkRequirement": tark,
        "rollbackVersion": rollback,
        "images": images,
        "migrations": read_migrations(Path(args.repo_root), commit, migration_directory),
    }
    reject_feature_flag_config(Path(args.repo_root), commit)
    config = read_config_contract(Path(args.repo_root), commit)
    if config is not None:
        manifest["config"] = config
    validate_manifest(manifest)
    output = Path(args.output)
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已生成 {output}")


if __name__ == "__main__":
    main()
