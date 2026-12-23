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
    parser.add_argument("mode", choices=("check", "upload", "verify-asset", "publish"))
    parser.add_argument("--tag", default=os.environ.get("TAG", ""))
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    args = parser.parse_args(argv)

    tag = args.tag.strip()
    repo = args.repo.strip()
    if not repo:
        fail("缺少 GITHUB_REPOSITORY")
    if not os.environ.get("GH_TOKEN", "").strip():
        fail("缺少 GH_TOKEN")
    validate_tag(tag)

    if args.mode == "check":
        _, created = ensure_draft_release(tag, repo)
        write_output("tag", tag)
        action = "已创建 draft" if created else "使用已有 draft"
        print(f"Release {tag} {action}，允许构建")
    elif args.mode == "upload":
        asset = os.environ.get("ASSET", MANIFEST_ASSET).strip() or MANIFEST_ASSET
        upload_asset(tag, repo, asset)
        print(f"已上传 {asset} 到 draft Release {tag}")
    elif args.mode == "verify-asset":
        release = fetch_release(tag, repo)
        asset = verify_draft_asset(release, tag)
        print(f"已验证 draft Release {tag} 包含 {MANIFEST_ASSET}（size={asset.get('size')}）")
    else:
        publish_release(tag, repo)
        print(f"已发布 Release {tag}，{MANIFEST_ASSET} 在发布前已上传")


if __name__ == "__main__":
    main()
