#!/usr/bin/env python3
"""Generate release-manifest.json for a service GitHub Release."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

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
    output = Path(args.output)
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已生成 {output}")


if __name__ == "__main__":
    main()
