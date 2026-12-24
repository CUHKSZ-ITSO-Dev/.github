#!/usr/bin/env python3
"""Validate and publish draft-first immutable GitHub Releases."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

TAG_RE = re.compile(r"^v\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
STABLE_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
MANIFEST_ASSET = "release-manifest.json"
RELEASE_FIELDS = "tagName,isDraft,isPrerelease,body,assets"


def fail(message: str) -> None:
    print(f"::error::{message}", file=sys.stderr)
    raise SystemExit(1)


def validate_tag(tag: str) -> None:
    if not tag:
        fail("缺少 release tag")
    if not TAG_RE.fullmatch(tag):
        fail(f"Release 标签格式无效：{tag}")


def next_patch_tag(releases: list[dict]) -> str:
    candidates: list[tuple[int, int, int]] = []
    for release in releases:
        if not isinstance(release, dict) or release.get("isDraft") or release.get("isPrerelease"):
            continue
        match = STABLE_TAG_RE.fullmatch(str(release.get("tagName", "")).strip())
        if match:
            candidates.append(tuple(int(part) for part in match.groups()))
    if not candidates:
        fail("没有可用的稳定 Release，无法自动计算下一个 patch 版本；请显式提供 release_tag")
    major, minor, patch = max(candidates)
    return f"v{major}.{minor}.{patch + 1}"


def list_releases(repo: str) -> list[dict]:
    proc = subprocess.run(
        ["gh", "api", f"repos/{repo}/releases?per_page=100"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(f"读取 Release 列表失败：{proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        fail(f"Release 列表 JSON 非法：{exc}")
    if not isinstance(data, list):
        fail("Release 列表 JSON 不是数组")
    return [
        {
            "tagName": str(item.get("tag_name", "")),
            "isDraft": bool(item.get("draft")),
            "isPrerelease": bool(item.get("prerelease")),
        }
        for item in data
        if isinstance(item, dict)
    ]


def tag_commit(tag: str, repo: str) -> str | None:
    proc = subprocess.run(
        ["gh", "api", f"repos/{repo}/git/ref/tags/{tag}"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        if "not found" in proc.stderr.lower():
            return None
        fail(f"读取 tag {tag} 失败：{proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        fail(f"tag {tag} JSON 非法：{exc}")
    obj = data.get("object") if isinstance(data, dict) else None
    if not isinstance(obj, dict):
        fail(f"tag {tag} JSON 缺少 object")
    sha = str(obj.get("sha", "")).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        fail(f"tag {tag} 的 object.sha 非法")
    return sha


def create_tag(tag: str, repo: str, commit: str) -> None:
    proc = subprocess.run(
        [
            "gh", "api", "--method", "POST", f"repos/{repo}/git/refs",
            "-f", f"ref=refs/tags/{tag}",
            "-f", f"sha={commit}",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(f"创建 tag {tag} 失败：{proc.stderr.strip()}；请确认 tag 不存在且 token 具备 contents: write 权限")


def resolve_tag(tag: str, repo: str) -> str:
    if tag:
        validate_tag(tag)
        return tag
    ref = os.environ.get("GITHUB_REF", "").strip()
    if ref != "refs/heads/main":
        fail("自动生成 Release tag 仅支持在 main 上触发；请显式提供 release_tag")
    commit = os.environ.get("GITHUB_SHA", "").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        fail("自动生成 Release tag 缺少合法 GITHUB_SHA；请显式提供 release_tag")
    releases = list_releases(repo)
    tag = next_patch_tag(releases)
    if any(item.get("tagName") == tag and item.get("isDraft") for item in releases):
        return tag
    existing = tag_commit(tag, repo)
    if existing is not None:
        if existing == commit:
            return tag
        fail(f"tag {tag} 已存在但指向 {existing}，不是当前提交 {commit}；请显式提供 release_tag")
    create_tag(tag, repo, commit)
    return tag


def asset_names(release: dict) -> list[str]:
    assets = release.get("assets") or []
    return [str(item.get("name", "")) for item in assets if isinstance(item, dict)]


def manifest_asset(release: dict) -> dict | None:
    for item in release.get("assets") or []:
        if isinstance(item, dict) and item.get("name") == MANIFEST_ASSET:
            return item
    return None


def check_release(release: dict, tag: str) -> None:
    validate_tag(tag)
    if release.get("tagName") != tag:
        fail(f"Release tag 不一致：期望 {tag}，实际 {release.get('tagName')}")
    if not str(release.get("body") or "").strip():
        fail("Release notes 不能为空，请使用 GitHub 自动生成发布说明")
    if release.get("isDraft") is True:
        return
    if MANIFEST_ASSET in asset_names(release):
        fail(f"Release {tag} 已发布且已存在 {MANIFEST_ASSET}，无需补构建，拒绝覆盖已发布清单")
    fail(
        f"Release {tag} 已发布且缺少 {MANIFEST_ASSET}；immutable release 不能在发布后上传 asset。"
        f"请使用新版本 tag 走 draft 流程：推送 tag 后触发 release workflow_dispatch"
        f"（workflow 会创建 draft Release 并在校验 manifest 后发布）"
    )


def verify_draft_asset(release: dict, tag: str) -> dict:
    validate_tag(tag)
    if release.get("isDraft") is not True:
        fail(f"Release {tag} 不是 draft，不能在发布前校验 {MANIFEST_ASSET}")
    asset = manifest_asset(release)
    if asset is None:
        fail(f"Release {tag} 的 draft 中缺少 {MANIFEST_ASSET} asset")
    state = asset.get("state")
    if state is not None and state != "uploaded":
        fail(f"Release {tag} 的 {MANIFEST_ASSET} asset 尚未上传完成：{state}")
    size = asset.get("size")
    if size is not None:
        try:
            size_value = int(size)
        except (TypeError, ValueError):
            fail(f"Release {tag} 的 {MANIFEST_ASSET} asset size 非法：{size!r}")
        if size_value <= 0:
            fail(f"Release {tag} 的 {MANIFEST_ASSET} asset 为空")
    return asset


def parse_release_json(raw: str, tag: str) -> dict:
    try:
        release = json.loads(raw)
    except json.JSONDecodeError as exc:
        fail(f"Release {tag} 返回的 JSON 非法：{exc}")
    if not isinstance(release, dict):
        fail(f"Release {tag} 返回的 JSON 不是对象")
    return release


def is_prerelease(tag: str) -> bool:
    return "-" in tag.split("+", 1)[0]


def try_fetch_release(tag: str, repo: str) -> dict | None:
    proc = subprocess.run(
        ["gh", "release", "view", tag, "--repo", repo, "--json", RELEASE_FIELDS],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        return parse_release_json(proc.stdout, tag)
    if "release not found" in proc.stderr.lower():
        return None
    fail(
        f"读取 Release {tag} 失败：{proc.stderr.strip()}；"
        f"请确认 Release 存在且 token 具备 contents: write 权限"
    )


def fetch_release(tag: str, repo: str) -> dict:
    release = try_fetch_release(tag, repo)
    if release is None:
        fail(f"Release {tag} 不存在（或 token 无权限读取 draft，需要 contents: write）")
    return release


def create_draft_release(tag: str, repo: str) -> None:
    command = [
        "gh", "release", "create", tag,
        "--repo", repo,
        "--draft",
        "--generate-notes",
        "--verify-tag",
    ]
    if is_prerelease(tag):
        command.append("--prerelease")
    proc = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(
            f"创建 draft Release {tag} 失败：{proc.stderr.strip()}；"
            f"请确认 tag 已存在、Release 尚未被并发创建，且 token 具备 contents: write 权限"
        )


def ensure_draft_release(tag: str, repo: str) -> tuple[dict, bool]:
    release = try_fetch_release(tag, repo)
    created = False
    if release is None:
        create_draft_release(tag, repo)
        created = True
        release = try_fetch_release(tag, repo)
        if release is None:
            fail(f"创建 draft Release {tag} 后仍无法读取")
    check_release(release, tag)
    return release, created


def upload_asset(tag: str, repo: str, asset: str) -> None:
    release = fetch_release(tag, repo)
    if release.get("isDraft") is not True:
        fail(f"Release {tag} 不是 draft，拒绝上传 {asset}（published release 不可补传 manifest）")
    proc = subprocess.run(
        ["gh", "release", "upload", tag, asset, "--repo", repo, "--clobber"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(f"上传 {asset} 到 draft Release {tag} 失败：{proc.stderr.strip()}")


def publish_draft(tag: str, repo: str) -> None:
    proc = subprocess.run(
        ["gh", "release", "edit", tag, "--repo", repo, "--draft=false"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        fail(f"发布 draft Release {tag} 失败：{proc.stderr.strip()}")


def publish_release(tag: str, repo: str) -> None:
    draft = fetch_release(tag, repo)
    verify_draft_asset(draft, tag)
    publish_draft(tag, repo)
    published = fetch_release(tag, repo)
    if published.get("isDraft") is not False:
        fail(f"Release {tag} 发布后仍不是已发布状态")
    if manifest_asset(published) is None:
        fail(f"Release {tag} 发布后缺少 {MANIFEST_ASSET} asset")


def write_output(key: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"{key}={value}\n")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("resolve", "check", "upload", "verify-asset", "publish"))
    parser.add_argument("--tag", default=os.environ.get("TAG", ""))
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(argv)

    tag = args.tag.strip()
    repo = args.repo.strip()
    if not repo:
        fail("缺少 GITHUB_REPOSITORY")
    if not os.environ.get("GH_TOKEN", "").strip():
        fail("缺少 GH_TOKEN")

    if args.mode == "resolve":
        resolved = resolve_tag(tag, repo)
        write_output("tag", resolved)
        print(f"Release tag: {resolved}")
    elif args.mode == "check":
        validate_tag(tag)
        _, created = ensure_draft_release(tag, repo)
        write_output("tag", tag)
        action = "已创建 draft" if created else "使用已有 draft"
        print(f"Release {tag} {action}，允许构建")
    elif args.mode == "upload":
        validate_tag(tag)
        asset = os.environ.get("ASSET", MANIFEST_ASSET).strip() or MANIFEST_ASSET
        upload_asset(tag, repo, asset)
        print(f"已上传 {asset} 到 draft Release {tag}")
    elif args.mode == "verify-asset":
        validate_tag(tag)
        release = fetch_release(tag, repo)
        asset = verify_draft_asset(release, tag)
        print(f"已验证 draft Release {tag} 包含 {MANIFEST_ASSET}（size={asset.get('size')}）")
    else:
        validate_tag(tag)
        publish_release(tag, repo)
        print(f"已发布 Release {tag}，{MANIFEST_ASSET} 在发布前已上传")


if __name__ == "__main__":
    main()
