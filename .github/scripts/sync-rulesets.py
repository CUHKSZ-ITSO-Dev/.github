#!/usr/bin/env python3
"""Sync repository main-branch rulesets from actions/ci-policy/rulesets.json."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "actions/ci-policy/rulesets.json"
API = "https://api.github.com"


def request(method: str, path: str, payload: dict | None = None):
    url = f"{API}{path}"
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req) as response:
            body = response.read().decode()
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise RuntimeError(f"{method} {path} -> {exc.code}: {detail[:1000]}") from None


def desired_ruleset(config: dict, repo_config: dict) -> dict:
    defaults = config["defaults"]
    checks = []
    for context in repo_config.get("required_checks", []):
        integration_id = 5384543 if context == "Tark Gate" else 15368
        checks.append({"context": context, "integration_id": integration_id})

    rules = [
        {"type": "deletion"},
        {"type": "non_fast_forward"},
    ]
    if repo_config.get(
        "required_signatures", defaults.get("required_signatures", False)
    ):
        rules.append({"type": "required_signatures"})
    rules.append(
        {
            "type": "required_status_checks",
            "parameters": {
                "strict_required_status_checks_policy": defaults[
                    "strict_required_status_checks_policy"
                ],
                "do_not_enforce_on_create": defaults["do_not_enforce_on_create"],
                "required_status_checks": checks,
            },
        }
    )
    rules.append(
        {
            "type": "pull_request",
            "parameters": {
                "required_approving_review_count": defaults[
                    "required_approving_review_count"
                ],
                "dismiss_stale_reviews_on_push": defaults[
                    "dismiss_stale_reviews_on_push"
                ],
                "required_reviewers": defaults.get("required_reviewers", []),
                "require_code_owner_review": defaults[
                    "require_code_owner_review"
                ],
                "require_last_push_approval": defaults[
                    "require_last_push_approval"
                ],
                "required_review_thread_resolution": defaults[
                    "required_review_thread_resolution"
                ],
                "require_extra_approval_for_unattributed_changes": defaults[
                    "require_extra_approval_for_unattributed_changes"
                ],
                "allowed_merge_methods": defaults["allowed_merge_methods"],
            },
        }
    )
    return {
        "name": defaults["ruleset_name"],
        "target": "branch",
        "enforcement": defaults["enforcement"],
        "conditions": {
            "ref_name": {
                "include": [defaults["branch"]],
                "exclude": [],
            }
        },
        "rules": rules,
        "bypass_actors": defaults.get("bypass_actors", []),
    }


def find_branch_ruleset(owner: str, repo: str, branch: str) -> dict | None:
    _, items = request("GET", f"/repos/{owner}/{repo}/rulesets?per_page=100")
    for item in items or []:
        if item.get("target") != "branch":
            continue
        _, full = request("GET", f"/repos/{owner}/{repo}/rulesets/{item['id']}")
        include = (
            ((full or {}).get("conditions") or {})
            .get("ref_name", {})
            .get("include", [])
        )
        if branch in include or "~DEFAULT_BRANCH" in include:
            return full
    return None


def main() -> int:
    if not os.environ.get("GH_TOKEN"):
        raise SystemExit("GH_TOKEN is required")
    config = json.loads(CONFIG.read_text())
    defaults = config["defaults"]
    owner = "CUHKSZ-ITSO-Dev"
    branch = defaults["branch"]
    failures = 0
    for full_name, repo_config in config["repositories"].items():
        if not full_name.startswith(f"{owner}/"):
            raise SystemExit(f"repository outside owner: {full_name}")
        repo = full_name.split("/", 1)[1]
        desired = desired_ruleset(config, repo_config)
        try:
            existing = find_branch_ruleset(owner, repo, branch)
            if existing:
                payload = desired
                request(
                    "PUT",
                    f"/repos/{owner}/{repo}/rulesets/{existing['id']}",
                    payload,
                )
                print(f"updated {full_name} ruleset {existing['id']}")
            else:
                request("POST", f"/repos/{owner}/{repo}/rulesets", desired)
                print(f"created {full_name} ruleset")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"failed {full_name}: {exc}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
