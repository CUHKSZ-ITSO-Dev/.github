import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_policy", Path(__file__).with_name("check_policy.py"))
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class CheckWorkflowPolicyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, rel, content):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_thin_shared_wrapper_is_allowed(self):
        path = self.write(".github/workflows/ci.yml", """\
name: CI
on: pull_request
jobs:
  check:
    name: Check
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/pr-check.yml@main
""")
        self.assertEqual(policy.validate(path, "CUHKSZ-ITSO-Dev/Chat"), [])

    def test_inline_run_in_new_workflow_is_rejected(self):
        path = self.write(".github/workflows/new.yml", """\
name: CI
on: pull_request
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
""")
        errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
        self.assertTrue(any("steps/run/shell" in e for e in errors))
        self.assertTrue(any("共享工作流" in e for e in errors))

    def test_direct_external_action_is_rejected(self):
        path = self.write(".github/workflows/new.yml", """\
name: CI
on: pull_request
jobs:
  check:
    uses: actions/checkout@v7.0.1
""")
        errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
        self.assertTrue(any("只允许 uses" in e for e in errors))

    def test_trigger_split_entry_is_allowed(self):
        path = self.write(".github/workflows/release.yml", """\
name: CI
on:
  workflow_dispatch:
jobs:
  release:
    name: 发布 Release
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/release-service.yml@main
""")
        self.assertEqual(policy.validate(path, "CUHKSZ-ITSO-Dev/Chat"), [])

    def test_job_level_event_skip_is_rejected(self):
        path = self.write(".github/workflows/ci.yml", """\
name: CI
on:
  pull_request:
  schedule:
    - cron: "0 9 * * *"
jobs:
  stale-pr:
    name: PR
    if: github.event_name == 'schedule'
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/stale-pr.yml@main
""")
        errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
        self.assertTrue(any("job 级 if" in e for e in errors))

    def test_edited_pull_request_trigger_is_rejected(self):
        for trigger in ("    types: [opened, edited]\n", "  pull_request: {types: [opened, edited]}\n"):
            path = self.write(".github/workflows/ci.yml", "name: CI\non:\n" + trigger + """\
jobs:
  check:
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/pr-check.yml@main
""")
            errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
            self.assertTrue(any("edited" in e for e in errors), trigger)

    def test_release_workflow_rejects_release_event_trigger(self):
        path = self.write(".github/workflows/ci.yml", """\
name: CI
on:
  workflow_dispatch:
  release:
    types: [published]
jobs:
  release:
    name: 发布 Release
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/release-service.yml@main
""")
        errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
        self.assertTrue(any("workflow_dispatch" in e for e in errors))

    def test_release_workflow_allows_workflow_dispatch_only(self):
        path = self.write(".github/workflows/ci.yml", """\
name: CI
on:
  workflow_dispatch:
jobs:
  release:
    name: 发布 Release
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/release-uniauth.yml@main
""")
        self.assertEqual(policy.validate(path, "CUHKSZ-ITSO-Dev/UniAuth"), [])

    def test_release_workflow_rejects_bare_and_flow_release_triggers(self):
        for on_block in ("on:\n  release:\n", "on: [workflow_dispatch, release]\n", "on: {workflow_dispatch: {}, release: {}}\n"):
            path = self.write(".github/workflows/ci.yml", "name: CI\n" + on_block + """\
jobs:
  release:
    name: 发布 Release
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/release-service.yml@main
""")
            errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
            self.assertTrue(any("release 事件" in e for e in errors), on_block)

    def test_release_workflow_rejects_push_tags_trigger(self):
        path = self.write(".github/workflows/ci.yml", """\
name: CI
on:
  workflow_dispatch:
  push:
    tags: ['v*']
jobs:
  release:
    name: 发布 Release
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/release-service.yml@main
""")
        errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
        self.assertTrue(any("push tags" in e for e in errors))

    def test_release_workflow_rejects_flow_push_tags_and_quoted_release_key(self):
        for extra in ("  push: {tags: ['v*']}\n", '  "release": {types: [published]}\n'):
            path = self.write(".github/workflows/ci.yml", "name: CI\non:\n  workflow_dispatch:\n" + extra + """\
jobs:
  release:
    name: 发布 Release
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/release-service.yml@main
""")
            errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
            self.assertTrue(any("release 事件" in e or "push tags" in e for e in errors), extra)

    def test_release_workflow_requires_workflow_dispatch(self):
        path = self.write(".github/workflows/ci.yml", """\
name: CI
on:
  pull_request:
jobs:
  release:
    name: 发布 Release
    uses: CUHKSZ-ITSO-Dev/.github/.github/workflows/release-service.yml@main
""")
        errors = policy.validate(path, "CUHKSZ-ITSO-Dev/Chat")
        self.assertTrue(any("workflow_dispatch" in e for e in errors))

    def test_cli_rejects_changed_workflow(self):
        path = self.write(".github/workflows/bad.yml", """\
name: Bad
on: pull_request
jobs:
  bad:
    steps:
      - run: echo bad
""")
        files = self.write("files.json", json.dumps([str(path)]))
        env = dict(os.environ, FILES_JSON=str(files), GITHUB_REPOSITORY="CUHKSZ-ITSO-Dev/Chat")
        old = {key: os.environ.get(key) for key in ("FILES_JSON", "GITHUB_REPOSITORY")}
        old_cwd = os.getcwd()
        os.environ.update(env)
        os.chdir(self.root)
        try:
            self.assertNotEqual(policy.main(), 0)
        finally:
            os.chdir(old_cwd)
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
